# QA Testing Agent

Portfolio project for AI-assisted website QA analysis with:

- `FastAPI` backend
- `Streamlit` dashboard
- `Playwright` browser automation
- `LangChain` + `OpenRouter` LLM integration
- `SQLite` analysis history
- `ReportLab` PDF reporting

![QA Testing Agent](QA%20Testing%20Agent_update.png)

## What It Does

Given a website URL, the system:

1. Discovers the site structure
2. Generates practical QA test cases
3. Executes safe UI tests
4. Captures failure screenshots
5. Produces findings and bug reports
6. Stores the run in SQLite
7. Exports a PDF QA report

Execution uses a hybrid strategy:

- rule-based Playwright locators first
- LLM-assisted selector resolution as a fallback when buttons or inputs are not matched by the default heuristics
- route and component discovery up front so commerce flows can be mapped before execution

## Safety Policy

The testing workflow is explicitly non-destructive.

Allowed:

- Open pages
- Navigate menus
- Open product pages
- Search products
- Add/remove cart items
- Increase/decrease quantity
- Validate forms
- Validate links
- Validate images
- Validate page loading

Forbidden:

- Checkout
- Payment pages
- Place Order
- Confirm Order
- OTP verification
- Real transactions
- Account registration

The agent skips restricted routes such as:

- `/checkout`
- `/payment`
- `/pay`
- `/order-confirmation`

It also skips actions with button labels like:

- `Checkout`
- `Pay Now`
- `Confirm Payment`
- `Place Order`

## Project Structure

```text
project/
app/
├── main.py
├── agents/
│   ├── discovery_agent.py
│   ├── test_case_agent.py
│   ├── bug_report_agent.py
│   └── report_agent.py
├── services/
│   ├── playwright_service.py
│   ├── llm_service.py
│   └── report_service.py
├── database/
│   └── sqlite_service.py
├── models/
│   └── schemas.py
frontend/
└── streamlit_app.py
reports/
screenshots/
```

## Setup

1. Create a virtual environment and install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

Recommended Python version: `3.11` or `3.12`. Newer Playwright builds may also work on `3.13`, but if your local environment hits wheel or browser-driver issues, use `3.11` or `3.12` first.

2. Configure environment variables:

```bash
cp .env.example .env
# lalu isi OPENROUTER_API_KEY di file .env
```

If `OPENROUTER_API_KEY` is not set, the app still works using deterministic fallback logic for test-case and bug-report generation.
In that mode, LLM-assisted selector fallback is also disabled, so element matching relies on the built-in Playwright heuristics only.

## Run

Backend:

```bash
uvicorn app.main:app --reload --port 8015
```

Frontend:

```bash
streamlit run frontend/streamlit_app.py --server.port 8502
```

If your backend runs on a different port, point Streamlit to it:

```bash
export QA_AGENT_API_BASE_URL="http://127.0.0.1:8000"
streamlit run frontend/streamlit_app.py --server.port 8502
```

Default local URLs:

- Backend: `http://127.0.0.1:8015`
- Frontend: `http://localhost:8502`

## API Endpoints

- `GET /health`
- `POST /api/analyze`
- `GET /api/history`
- `GET /api/history/{analysis_id}`
- `POST /api/history/{analysis_id}/export-pdf`
- `GET /api/reports/{filename}`
- `GET /api/screenshots/{filename}`

## Notes

- This project is practical and portfolio-focused rather than exhaustive.
- It demonstrates agent-style orchestration instead of a single hard-coded Playwright script.
- For real production QA, you would usually add async jobs, richer selectors, retries, multi-viewport execution, and a deeper assertion library.
- The repository intentionally ignores local AI tooling/config folders, `.env`, generated screenshots, generated PDFs, and the SQLite database.
