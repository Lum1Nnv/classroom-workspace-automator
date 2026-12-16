import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from urllib import request as url_request
from urllib.error import HTTPError

import customtkinter as ctk
from dotenv import load_dotenv
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

load_dotenv(override=True)

OBSIDIAN_VAULT_PATH = os.getenv("OBSIDIAN_VAULT_PATH", "./vault")
WORKSPACE_PATH = os.getenv("WORKSPACE_PATH", "./workspace")

AI_PROVIDER = os.getenv("AI_PROVIDER", "none").lower()
AI_API_KEY = os.getenv("AI_API_KEY") or os.getenv("GEMINI_API_KEY") or ""
AI_MODEL = os.getenv(
    "AI_MODEL",
    "gemini-2.5-flash" if AI_PROVIDER == "gemini" else "openai/gpt-4o-mini",
)
AI_BASE_URL = os.getenv("AI_BASE_URL", "https://openrouter.ai/api/v1")

if AI_PROVIDER == "gemini" and AI_API_KEY:
    from google import genai

SCOPES = [
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.me.readonly",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger(__name__)

LANG_EXTENSIONS = {
    "python": ".py", "py": ".py",
    "csharp": ".cs", "cs": ".cs",
    "java": ".java",
    "javascript": ".js", "js": ".js",
    "typescript": ".ts", "ts": ".ts",
    "cpp": ".cpp", "c++": ".cpp", "c": ".c",
    "html": ".html", "css": ".css",
    "sql": ".sql", "json": ".json",
    "xml": ".xml", "yaml": ".yaml", "yml": ".yaml",
    "bash": ".sh", "shell": ".sh", "sh": ".sh",
    "go": ".go", "rust": ".rs", "rb": ".rb", "ruby": ".rb",
    "php": ".php", "swift": ".swift", "kotlin": ".kt",
}

_CODE_BLOCK_RE = re.compile(
    r"```(\w*)\n"
    r"(?://\s*(.+?)\n|#\s*(.+?)\n)?"
    r"(.*?)\n"
    r"```",
    re.DOTALL,
)


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()


def parse_code_blocks(text: str) -> list[tuple[str, str]]:
    results: list[tuple[str, str]] = []
    for i, (lang, comment_slash, comment_hash, code) in enumerate(
        _CODE_BLOCK_RE.findall(text)
    ):
        fname = (comment_slash or comment_hash or "").strip()
        if not fname:
            ext = LANG_EXTENSIONS.get(lang.lower(), ".txt")
            fname = f"file_{i}{ext}"
        results.append((fname, code.strip()))
    return results


def build_obsidian_note(
    title: str,
    course_name: str,
    task_dir: str,
    description: str,
    ai_response: str = "",
) -> str:
    frontmatter = (
        "---\n"
        f'title: "{title}"\n'
        f'course: "{course_name}"\n'
        f"status: {'processed' if ai_response else 'prepared'}\n"
        f'workspace_path: "{task_dir}"\n'
        f"date: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        "---\n\n"
    )
    body = f"## Assignment Description\n\n{description}\n"
    if ai_response:
        body += f"\n## Notes / Output\n\n{ai_response}\n"
    return frontmatter + body


def build_task_file(
    title: str,
    course_name: str,
    description: str,
    notes: str,
    task_dir: str,
) -> str:
    return (
        f"# Task: {title}\n\n"
        f"**Course:** {course_name}\n"
        f"**Workspace:** `{task_dir}`\n"
        f"**Date:** {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
        f"---\n\n"
        f"## Description\n\n{description}\n\n"
        f"---\n\n"
        f"## Notes\n\n{notes}\n"
    )


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class ClassroomSyncApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Classroom Workspace Automator")
        self.geometry("720x850")

        self.service = None
        self.courses_dict: dict[str, str] = {}
        self.tasks_list: list[dict] = []
        self.selected_task = ctk.StringVar()

        ctk.CTkLabel(self, text="1. Select Course:", font=("", 14, "bold")).pack(pady=(10, 0))
        self.course_combo = ctk.CTkOptionMenu(
            self, values=["Loading..."], command=self._on_course_select, width=620
        )
        self.course_combo.pack(pady=5)

        ctk.CTkLabel(self, text="2. Select Assignment:", font=("", 14, "bold")).pack()
        self.tasks_frame = ctk.CTkScrollableFrame(self, width=620, height=150)
        self.tasks_frame.pack(pady=5)

        ctk.CTkLabel(self, text="3. Description (editable):", font=("", 14, "bold")).pack()
        self.desc_text = ctk.CTkTextbox(self, width=620, height=150)
        self.desc_text.pack(pady=5)

        ctk.CTkLabel(self, text="4. Prompt / Additional Instructions:", font=("", 14, "bold")).pack()
        self.prompt_text = ctk.CTkTextbox(self, width=620, height=80)
        self.prompt_text.pack(pady=5)
        self.prompt_text.insert("0.0", "Summarize requirements and generate starter structure.")

        self.status = ctk.CTkLabel(self, text="Authenticating...", text_color="gray")
        self.status.pack(pady=5)

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.pack(pady=10)

        self.btn_prepare = ctk.CTkButton(
            btn_frame,
            text="Prepare Workspace",
            command=self._run_prepare,
            state="disabled",
            width=200,
            fg_color="#2b6cb0",
        )
        self.btn_prepare.grid(row=0, column=0, padx=8)

        self.btn_ai = ctk.CTkButton(
            btn_frame,
            text="Process with LLM",
            command=self._run_ai,
            state="disabled",
            width=200,
            fg_color="#38a169" if AI_API_KEY else "#555",
        )
        self.btn_ai.grid(row=0, column=1, padx=8)

        if not AI_API_KEY or AI_PROVIDER == "none":
            self.btn_ai.configure(state="disabled")

        self._reset_token_if_scopes_changed()
        threading.Thread(target=self._auth, daemon=True).start()

    @staticmethod
    def _reset_token_if_scopes_changed():
        # Drop cached token if required OAuth scopes changed
        if os.path.exists("token.json"):
            with open("token.json", "r", encoding="utf-8") as fh:
                if "classroom.coursework.me.readonly" not in fh.read():
                    os.remove("token.json")
                    logger.info("Removed outdated token.json due to scope mismatch")

    def _get_selected_task(self) -> dict | None:
        task_id = self.selected_task.get()
        return next((item for item in self.tasks_list if item["id"] == task_id), None)

    def _set_status(self, text: str, color: str = "gray"):
        self.after(0, lambda: self.status.configure(text=text, text_color=color))

    def _enable_buttons(self):
        self.after(0, lambda: self.btn_prepare.configure(state="normal"))
        if AI_API_KEY and AI_PROVIDER != "none":
            self.after(0, lambda: self.btn_ai.configure(state="normal"))

    def _auth(self):
        try:
            creds = None
            if os.path.exists("token.json"):
                creds = Credentials.from_authorized_user_file("token.json", SCOPES)
            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token:
                    creds.refresh(Request())
                else:
                    flow = InstalledAppFlow.from_client_secrets_file(
                        "credentials.json", SCOPES
                    )
                    creds = flow.run_local_server(port=0)
                with open("token.json", "w", encoding="utf-8") as fh:
                    fh.write(creds.to_json())

            self.service = build("classroom", "v1", credentials=creds)
            courses = (
                self.service.courses()
                .list(studentId="me", courseStates=["ACTIVE"])
                .execute()
                .get("courses", [])
            )
            self.courses_dict = {course["name"]: course["id"] for course in courses}

            if self.courses_dict:
                self.after(
                    0,
                    lambda: self.course_combo.configure(
                        values=list(self.courses_dict.keys())
                    ),
                )
            self._set_status("Ready", "green")
            logger.info("Authenticated successfully (%d active courses)", len(self.courses_dict))

        except Exception:
            logger.exception("Authentication failed")
            self._set_status("Authentication error (check console)", "red")

    def _on_course_select(self, course_name: str):
        self._set_status("Loading assignments...", "cyan")
        threading.Thread(
            target=self._load_tasks, args=(course_name,), daemon=True
        ).start()

    def _load_tasks(self, course_name: str):
        try:
            course_id = self.courses_dict[course_name]
            tasks = (
                self.service.courses()
                .courseWork()
                .list(courseId=course_id)
                .execute()
                .get("courseWork", [])
            )
            self.tasks_list = tasks

            def _populate():
                for widget in self.tasks_frame.winfo_children():
                    widget.destroy()
                for task in tasks:
                    ctk.CTkRadioButton(
                        self.tasks_frame,
                        text=task["title"],
                        variable=self.selected_task,
                        value=task["id"],
                        command=self._on_task_pick,
                    ).pack(anchor="w", pady=2)

            self.after(0, _populate)
            self._set_status("Ready", "green")
            logger.info("Loaded %d assignments for %s", len(tasks), course_name)

        except Exception:
            logger.exception("Failed to load assignments")
            self._set_status("Failed to load assignments", "red")

    def _on_task_pick(self):
        task = self._get_selected_task()
        if not task:
            logger.warning("Assignment not found (id=%s)", self.selected_task.get())
            return
        self.desc_text.delete("0.0", "end")
        self.desc_text.insert("0.0", task.get("description", "No description provided."))
        self.btn_prepare.configure(state="normal")
        if AI_API_KEY and AI_PROVIDER != "none":
            self.btn_ai.configure(state="normal")

    def _run_prepare(self):
        task = self._get_selected_task()
        if not task:
            self._set_status("Select an assignment first", "red")
            return

        description = self.desc_text.get("1.0", "end").strip()
        notes = self.prompt_text.get("1.0", "end").strip()
        course_name = self.course_combo.get()

        self.btn_prepare.configure(state="disabled")
        self.btn_ai.configure(state="disabled")
        self._set_status("Preparing workspace...", "cyan")
        threading.Thread(
            target=self._prepare_env,
            args=(task, description, notes, course_name),
            daemon=True,
        ).start()

    def _prepare_env(self, task: dict, description: str, notes: str, course_name: str):
        try:
            safe_course = sanitize_filename(course_name)
            safe_task = sanitize_filename(task["title"])
            task_dir = os.path.join(WORKSPACE_PATH, safe_course, safe_task)
            obsidian_dir = os.path.join(OBSIDIAN_VAULT_PATH, safe_course)
            os.makedirs(task_dir, exist_ok=True)
            os.makedirs(obsidian_dir, exist_ok=True)

            task_content = build_task_file(
                title=task["title"],
                course_name=course_name,
                description=description,
                notes=notes,
                task_dir=task_dir,
            )
            task_path = os.path.join(task_dir, "TASK.md")
            with open(task_path, "w", encoding="utf-8") as fh:
                fh.write(task_content)
            logger.info("Created %s", task_path)

            note = build_obsidian_note(
                title=task["title"],
                course_name=safe_course,
                task_dir=task_dir,
                description=description,
            )
            note_path = os.path.join(obsidian_dir, f"{safe_task}.md")
            with open(note_path, "w", encoding="utf-8") as fh:
                fh.write(note)
            logger.info("Saved Obsidian note: %s", note_path)

            if hasattr(os, "startfile"):
                try:
                    os.startfile(task_dir)
                except OSError:
                    pass

            self._set_status(f"Workspace ready: {task_dir}", "green")

        except Exception as exc:
            logger.exception("Workspace preparation error")
            self._set_status(f"Error: {str(exc)[:100]}", "red")

        self._enable_buttons()

    def _run_ai(self):
        task = self._get_selected_task()
        if not task:
            self._set_status("Select an assignment first", "red")
            return

        description = self.desc_text.get("1.0", "end").strip()
        user_prompt = self.prompt_text.get("1.0", "end").strip()
        course_name = self.course_combo.get()

        self.btn_prepare.configure(state="disabled")
        self.btn_ai.configure(state="disabled")
        self._set_status("Sending request to LLM...", "cyan")
        threading.Thread(
            target=self._call_ai,
            args=(task, description, user_prompt, course_name),
            daemon=True,
        ).start()

    def _query_gemini(self, prompt: str, max_retries: int = 5) -> str:
        client = genai.Client(api_key=AI_API_KEY)
        for attempt in range(1, max_retries + 1):
            try:
                logger.info("Gemini API request (attempt %d/%d)", attempt, max_retries)
                self._set_status(f"Querying Gemini ({attempt}/{max_retries})...", "cyan")
                resp = client.models.generate_content(model=AI_MODEL, contents=prompt)
                return resp.text
            except (genai.errors.ClientError, genai.errors.ServerError) as err:
                code = getattr(err, "code", 0)
                if code == 429 and "limit: 0" in str(err):
                    raise RuntimeError("API quota exhausted (limit: 0). Check API key or switch provider.") from err
                # Exponential backoff on rate limit or transient 503
                if code in (429, 503) and attempt < max_retries:
                    wait = min(2 ** attempt, 30)
                    logger.warning("HTTP %d, retrying in %ds (%d/%d)", code, wait, attempt, max_retries)
                    self._set_status(f"Rate limited, retrying in {wait}s ({attempt}/{max_retries})...", "orange")
                    time.sleep(wait)
                else:
                    raise
        raise RuntimeError("No response from Gemini API")

    @staticmethod
    def _query_openai(prompt: str) -> str:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {AI_API_KEY}",
        }
        body = json.dumps({
            "model": AI_MODEL,
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")

        req = url_request.Request(
            f"{AI_BASE_URL}/chat/completions",
            data=body,
            headers=headers,
            method="POST",
        )
        logger.info("POST %s/chat/completions (model=%s)", AI_BASE_URL, AI_MODEL)
        try:
            with url_request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"]
        except HTTPError as exc:
            error_body = exc.read().decode("utf-8", errors="replace")
            logger.error("API returned HTTP %d: %s", exc.code, error_body[:200])
            raise RuntimeError(f"API error {exc.code}: {error_body[:100]}") from exc

    def _call_ai(
        self,
        task: dict,
        description: str,
        user_prompt: str,
        course_name: str,
    ):
        try:
            full_prompt = f"TASK DESCRIPTION:\n{description}\n\nINSTRUCTIONS:\n{user_prompt}"

            if AI_PROVIDER == "gemini":
                ai_text = self._query_gemini(full_prompt)
            else:
                ai_text = self._query_openai(full_prompt)

            logger.info("Received response (%d chars)", len(ai_text))
            code_blocks = parse_code_blocks(ai_text)

            safe_course = sanitize_filename(course_name)
            safe_task = sanitize_filename(task["title"])
            task_dir = os.path.join(WORKSPACE_PATH, safe_course, safe_task)
            obsidian_dir = os.path.join(OBSIDIAN_VAULT_PATH, safe_course)
            os.makedirs(task_dir, exist_ok=True)
            os.makedirs(obsidian_dir, exist_ok=True)

            for filename, code in code_blocks:
                filepath = os.path.join(task_dir, filename)
                with open(filepath, "w", encoding="utf-8") as fh:
                    fh.write(code)
                logger.info("Saved %s", filepath)

            note = build_obsidian_note(
                title=task["title"],
                course_name=safe_course,
                task_dir=task_dir,
                description=description,
                ai_response=ai_text,
            )
            note_path = os.path.join(obsidian_dir, f"{safe_task}.md")
            with open(note_path, "w", encoding="utf-8") as fh:
                fh.write(note)
            logger.info("Saved Obsidian note: %s", note_path)

            self._set_status(f"Completed ({len(code_blocks)} files saved)", "green")

        except Exception as exc:
            logger.exception("LLM processing error")
            self._set_status(f"Error: {str(exc)[:100]}", "red")

        self._enable_buttons()


if __name__ == "__main__":
    app = ClassroomSyncApp()
    app.mainloop()
