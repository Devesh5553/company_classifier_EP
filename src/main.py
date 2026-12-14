
import os
import re
import json
import pandas as pd
from tqdm import tqdm

from src.research import research_company
from src.classifier import classify_company

# --------------------------------------------------
# 1. Configuration
# --------------------------------------------------


INPUT_FILE = "data/companies.xlsx"
OUTPUT_FILE = "data/results.xlsx"

PROGRESS_FILE = "data/progress.json"
CACHE_FILE = "data/research_cache.json"

COMPANY_COLUMN = "Company Name"

OUTPUT_COLUMNS = [
    "Company Name",
    "Origin",
    "Event",
    "Category",
    "Company Type",
]

os.makedirs("data", exist_ok=True)


# --------------------------------------------------
# 2. Helper functions
# --------------------------------------------------

def normalize_name(name):
    return re.sub(r"\s+", " ", str(name).strip().lower())


def save_json(data, filepath):
    temp_file = filepath + ".tmp"

    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    os.replace(temp_file, filepath)


def save_excel(results):
    pd.DataFrame(
        results,
        columns=OUTPUT_COLUMNS
    ).to_excel(
        OUTPUT_FILE,
        index=False
    )


def is_quota_error(error):
    message = str(error).lower()

    return any(term in message for term in [
        "resource_exhausted",
        "quota exhausted",
        "quota exceeded",
        "per day",
        "generate_content_free_tier_requests",
        "429"
    ])


# --------------------------------------------------
# 3. Process companies
# --------------------------------------------------

def process_companies():

    if not os.path.exists(INPUT_FILE):
        raise FileNotFoundError(
            f"Excel file not found: {INPUT_FILE}"
        )

    df = pd.read_excel(INPUT_FILE)

    if COMPANY_COLUMN not in df.columns:
        raise ValueError(
            f"Column '{COMPANY_COLUMN}' not found"
        )

    original_count = len(df)

    # Remove empty names
    df = df.dropna(subset=[COMPANY_COLUMN]).copy()

    # Normalize names and remove duplicates
    df["Normalized Name"] = (
        df[COMPANY_COLUMN]
        .astype(str)
        .apply(normalize_name)
    )

    df = df.drop_duplicates(
        subset=["Normalized Name"],
        keep="first"
    ).copy()

    print(f"Original rows: {original_count}")
    print(f"Unique companies: {len(df)}")
    print(f"Duplicates removed: {original_count - len(df)}")

    results = []
    completed = set()
    research_cache = {}

    # --------------------------------------------------
    # 4. Load previous Excel results
    # --------------------------------------------------

    if os.path.exists(OUTPUT_FILE):

        try:
            previous = pd.read_excel(OUTPUT_FILE)

            if all(col in previous.columns for col in OUTPUT_COLUMNS):
                results = previous[OUTPUT_COLUMNS].to_dict("records")

        except Exception as e:
            print(f"Could not load previous results: {e}")

    # --------------------------------------------------
    # 5. Load progress tracker
    # --------------------------------------------------

    if os.path.exists(PROGRESS_FILE):

        try:
            with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
                progress = json.load(f)

            completed = set(progress.get("completed", []))

        except Exception as e:
            print(f"Could not load progress file: {e}")

    else:
        # First run with the new progress system.
        # Migrate previous successful results.
        # Unverified/N/A rows are retried because they may
        # have been caused by earlier API quota failures.

        for row in results:

            name = normalize_name(row.get("Company Name", ""))

            if not name:
                continue

            failed_or_unverified = (
                row.get("Origin") == "Unverified"
                and row.get("Event") == "N/A"
                and row.get("Category") == "N/A"
            )

            if not failed_or_unverified:
                completed.add(name)

        save_json(
            {"completed": sorted(completed)},
            PROGRESS_FILE
        )

    # --------------------------------------------------
    # 6. Load research cache
    # --------------------------------------------------

    if os.path.exists(CACHE_FILE):

        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                research_cache = json.load(f)

        except Exception as e:
            print(f"Could not load research cache: {e}")

    print("\n========== PROCESSING SUMMARY ==========")
    print(f"Total companies: {len(df)}")
    print(f"Already completed: {len(completed)}")
    print(f"Remaining: {len(df) - len(completed)}")
    print("========================================\n")

    # --------------------------------------------------
    # 7. Process remaining companies
    # --------------------------------------------------

    quota_stopped = False

    for _, row in tqdm(
        df.iterrows(),
        total=len(df),
        desc="Classifying companies"
    ):

        company = str(row[COMPANY_COLUMN]).strip()
        normalized_company = normalize_name(company)

        if not company or normalized_company in completed:
            continue

        try:

            # ------------------------------------------
            # Research with caching
            # ------------------------------------------

            if normalized_company in research_cache:

                print(f"\nUsing cached research: {company}")

                research_results = research_cache[normalized_company]

            else:

                print(f"\nResearching: {company}")

                research_results = research_company(company)

                research_cache[normalized_company] = research_results

                save_json(research_cache, CACHE_FILE)

            # ------------------------------------------
            # Gemini classification
            # ------------------------------------------

            print(f"Classifying: {company}")

            classification = classify_company(
                company,
                research_results
            )

            # ------------------------------------------
            # Prepare result
            # ------------------------------------------

            result = {
                "Company Name": company,
                "Origin": classification["origin"],
                "Event": ", ".join(classification["event"]) or "N/A",
                "Category": ", ".join(classification["category"]) or "N/A",
                "Company Type": ", ".join(classification.get("company_type", [])) or "N/A",
            }

            # Replace any older row for this company
            results = [
                r for r in results
                if normalize_name(r.get("Company Name", ""))
                != normalized_company
            ]

            results.append(result)

            # Mark completed only after successful classification
            completed.add(normalized_company)

            # Save progress and Excel
            save_excel(results)

            save_json(
                {"completed": sorted(completed)},
                PROGRESS_FILE
            )

            print(f"Saved: {company}")

        except Exception as e:

            print(f"\nError processing {company}: {e}")

            # Quota exhaustion: stop immediately
            if is_quota_error(e):

                print("\nGemini quota exhausted.")
                print("Stopping safely. Your completed results are saved.")

                quota_stopped = True
                break

            # Other failures are not marked completed.
            # They will be retried on the next run.
            continue

    # --------------------------------------------------
    # 8. Final report
    # --------------------------------------------------

    final_df = pd.DataFrame(
        results,
        columns=OUTPUT_COLUMNS
    )

    print("\n========== PROCESSING REPORT ==========")

    print(f"Completed companies: {len(completed)}")
    print(f"Remaining companies: {len(df) - len(completed)}")

    if not final_df.empty:

        print("\nEvent distribution:")
        print(
            final_df["Event"]
            .str.split(", ")
            .explode()
            .value_counts()
        )

        print("\nCategory distribution:")
        print(final_df["Category"].value_counts())

        print("\nOrigin distribution:")
        print(final_df["Origin"].value_counts())

    print(f"\nResults saved: {OUTPUT_FILE}")
    print(f"Progress saved: {PROGRESS_FILE}")
    print(f"Research cache: {CACHE_FILE}")

    if quota_stopped:
        print("\nStopped because Gemini quota was exhausted.")
        print("Run the same command again after quota reset.")


# --------------------------------------------------
# 9. Execute
# --------------------------------------------------

if __name__ == "__main__":
    process_companies()
