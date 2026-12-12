# Leaksee Web

> Privacy-first, AI-assisted personal expense tracker built with Python and Flet Web.

**Created and maintained by VISHNU A**

[![Python](https://img.shields.io/badge/python-3.12-blue)](https://www.python.org/)
[![Framework](https://img.shields.io/badge/framework-Flet%20Web-purple)](https://flet.dev/)
[![Platform](https://img.shields.io/badge/platform-Web-teal)](#running-the-web-app)

Leaksee is a responsive personal finance web application focused on expense tracking, deterministic financial analytics, local SQLite privacy, and optional AI-assisted insights.

---

## Features

### Dashboard
- Real-time financial position & balance card
- Income and expense summaries
- Category spending & income breakdowns
- Recent transaction history and quick entry

### Transaction Management
- Income and expense tracking
- Custom categories and subcategories
- Transaction editing and deletion
- Search and date/type/category filtering

### Financial Analytics
- Custom date-range analysis
- Monthly and yearly views
- Net gain/loss calculations & simulator
- Category distribution charts & spending insights
- CSV and Audit PDF ledger exports with browser download

### Personalization
- User profile & profession-based onboarding
- Custom categories, subcategories, colors, and icons
- Multi-currency formatting (`INR`, `USD`, `EUR`, `GBP`)
- Dynamic Light / Dark / System theme switching

### AI Assistance
Leaksee can optionally use Google Gemini for AI-assisted functionality such as:
- Transaction category suggestions
- Context-aware financial Q&A and affordability checks
- Natural language transaction previews requiring explicit confirmation before saving

---

## Architecture

```text
leaksee-web/
├── main.py                  # Flet Web application entry point & responsive shell
├── config/
│   ├── settings.py          # App constants, currencies, and environment settings
│   └── theme_manager.py     # Dynamic Light/Dark theme state & palette tokens
├── database/
│   ├── database.py          # SQLAlchemy SQLite engine & auto-migrations
│   ├── models.py            # ORM models
│   └── repositories/        # Data access repositories
├── services/                # Business logic, analytics, calculations & AI service
├── components/              # Reusable Flet UI components
├── screens/                 # Web views (onboarding, dashboard, transactions, analytics, assistant, settings)
├── utils/                   # Storage, validation, formatting, PDF export, Flet compat
├── assets/                  # Web app icon & favicon
├── tests/                   # Pytest test suite
├── pyproject.toml           # Flet web app & dependency configuration
├── requirements.txt         # Production dependencies
└── requirements-dev.txt     # Development & test dependencies
```

---

## Running the Web App

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Optional: copy `.env.example` to `.env` and set `GEMINI_API_KEY` if you want cloud AI assistance.
3. Start the web application:
   ```bash
   python main.py
   ```
   Or run with Flet hot reload:
   ```bash
   flet run --web main.py
   ```
   For headless server mode (without auto-opening a browser tab):
   ```bash
   python main.py --headless
   ```
   You can configure `HOST` (default `127.0.0.1`) and `PORT` (default `8550`) via environment variables.

---

## Testing

```bash
pip install -r requirements-dev.txt
pytest -q
```
