# Classroom Workspace Automator

A Python desktop utility that syncs coursework from Google Classroom via REST API (OAuth 2.0), generates structured local project directories, and exports formatted Markdown notes with YAML frontmatter for Obsidian. Optionally integrates with Gemini or OpenAI-compatible APIs to parse requirements and extract starter code blocks.

## Features

- **Google Classroom OAuth 2.0 Sync:** Fetches active courses and coursework descriptions using read-only Classroom scopes and local token caching (`token.json`).
- **Workspace & Obsidian Export:** Automatically creates sanitized directory trees, `TASK.md` briefs, and Obsidian Markdown notes with YAML metadata.
- **Optional LLM Processing:** Supports Google Gemini SDK (with exponential backoff on HTTP 429/503) and OpenAI-compatible REST endpoints, extracting fenced code blocks via regex into separate files.
- **Threaded Desktop UI:** Built with `CustomTkinter` using background worker threads so network I/O does not block the interface.

## Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Enable the **Google Classroom API** in Google Cloud Console, download your OAuth 2.0 Desktop client secret as `credentials.json`, and place it in the project root.
3. Copy `.env.example` to `.env` and adjust output directories (and optional API settings):
   ```bash
   cp .env.example .env
   ```
4. Run the application:
   ```bash
   python main.py
   ```
