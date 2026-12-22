# Python Developer Assignments

This repository contains two Python-based assignments demonstrating web scraping, browser automation, PDF extraction, and LLM integration.

## Project Overview

### Assignment 1: BSE Top Gainers Scraper

A web scraping application built using **Python, Playwright, Chromium, and Flask** to retrieve and display the latest BSE top gainers.

**Key Features**
- Uses Playwright with headless Chromium to load the BSE website.
- Waits for Angular-based table hydration using `wait_for_function()` instead of relying on fixed delays.
- Extracts table data directly from the DOM.
- Dynamically maps columns using table header names, with positional fallback.
- Extracts security codes and stock symbols from individual row links.
- Implements basic browser fingerprint handling, including realistic User-Agent, locale, viewport, and `navigator.webdriver` masking.
- Caches scraped results for 30 seconds to reduce unnecessary browser launches.
- Frontend automatically polls for updated data every 60 seconds.
- Includes a manual Refresh button to fetch the latest results.

**How to Run**

1. Install the project dependencies:

   ```bash
   pip install -r requirements.txt
   ```

2. Install Playwright Chromium:

   ```bash
   playwright install chromium
   ```

3. Start the application:

   ```bash
   python app.py
   ```

4. Open the application in your browser:

   http://localhost:5000

---

### Assignment 2: PDF Extractor

A Python-based PDF extraction application that processes PDF documents and integrates with an LLM for intelligent document processing.

**Key Features**
- Extracts content from PDF documents.
- Uses Gemini as the configured LLM provider.
- Supports API-based LLM integration through environment variables.
- Keeps API credentials separate from application source code using a `.env` file.

**Environment Configuration**

Create a `.env` file in the project root directory:

```env
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_gemini_api_key
```

Replace `your_gemini_api_key` with your actual Google Gemini API key.

**How to Run**

1. Install dependencies (if not already installed):

   ```bash
   pip install -r requirements.txt
   ```

2. Configure the `.env` file with your Gemini API key.

3. Execute the PDF extractor:

   ```bash
   python pdf.py
   ```

The PDF extractor can be launched directly without starting the Flask application.

---

## Prerequisites

Ensure the following are installed:

- Python 3.9 or higher
- pip (Python package manager)
- Chromium browser (installed through Playwright)
- Google Gemini API key (for Assignment 2)

## Installation

Clone or download the repository and navigate to the project directory.

```bash
pip install -r requirements.txt
playwright install chromium
```

## Important Notes

- Keep your `.env` file private and never commit API keys to version control.
- Ensure all required dependencies are installed before executing either assignment.
- Assignment 1 requires an active internet connection to access BSE data.
- Assignment 2 requires a valid Gemini API key and internet connectivity for LLM requests.

## Assignment Execution Summary

| Assignment | File | Execution |
|---|---|---|
| BSE Top Gainers Scraper | `app.py` | `python app.py` |
| PDF Extractor | `pdf.py` | `python pdf.py` |

