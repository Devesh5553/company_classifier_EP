# Company Classifier

A FastAPI web application that researches companies via Tavily web search and classifies them using Gemini for **ElitePlus Business Services** events (`Vinyl India`, `IMBM`, `Films`), exporting a formatted Excel workbook.

## Features
- **Case-insensitive Excel upload**: Accepts `.xlsx`/`.xls` with a `Company name` column (any case), removes empty rows and duplicates.
- **5-source company research**: Queries Tavily for official About Us pages, LinkedIn, ZaubaCorp, and IndiaMART while keeping prompt tokens compact.
- **Server-key-first with user fallback**: Uses server `.env` keys first and only prompts the user for their own Gemini/Tavily key if a rate or quota limit is hit.
- **Resumable pipeline**: Saves per-company progress and shares a research cache so interrupted or quota-paused runs resume from where they stopped (built for 500–1,000+ companies).
- **Formatted Excel output**: Exports `classified_companies.xlsx` with `Classified Companies` and `Summary` sheets.

## Setup

1. **Create and activate a virtual environment:**
   ```bash
   python -m venv venv
   # Windows
   venv\Scripts\activate
   # macOS / Linux
   source venv/bin/activate
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and fill in your API keys:
   ```env
   TAVILY_API_KEY=your_tavily_api_key
   GEMINI_API_KEY=your_gemini_api_key
   ```

4. **Run the web app:**
   ```bash
   uvicorn src.app:app --reload
   ```
   Open `http://127.0.0.1:8000` in your browser.

## Production Note
Run with `--workers 1` (`uvicorn src.app:app --host 0.0.0.0 --port 8000 --workers 1`) and mount persistent storage for `data/` so in-memory job controls and saved progress/cache persist across restarts.
