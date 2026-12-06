"""Windows desktop companion: avatar, chat, microphone, and local screen questions."""

from __future__ import annotations

import math
import os
import re
import subprocess
import threading
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from config.settings import Settings
from core.brain import JarvisBrain
from core.provider_factory import create_conversation
from core.workflows import Workflow, WorkflowScheduler
from integrations.gmail import GmailConnector
from integrations.home_assistant import HomeAssistantConnector
from integrations.oauth import WindowsTokenVault
from integrations.slack import SlackConnector
from integrations.spotify import SpotifyConnector, WindowsDpapiTokenVault
from security.activation import ActivationError, OwnerActivationGate, OwnerCodeGate
from security.audit import AuditLogger
from security.permissions import PermissionPolicy, RiskLevel
from tools.computer_search import ComputerFileSearch
from tools.document_context import DocumentContext
from tools.filesystem import WorkspaceFileTools
from tools.project_editor import ProjectFileTools, developer_mode_enabled
from tools.registry import Tool, ToolArguments, build_default_registry
from tools.screen_context import capture_screen_jpeg
from voice.audio_input import AudioInputError, MicrophoneRecorder
from voice.language import ConversationLanguage
from voice.session import speech_friendly_response
from voice.speech_output import PiperSpeaker, SpeechOutputError
from voice.transcription import FasterWhisperTranscriber, TranscriptionError
from voice.wake_listener import WakeWordError, WakeWordListener


def _load_environment() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()


def _authorize(root: tk.Tk, settings: Settings) -> bool:
    owner = OwnerActivationGate(settings.owner_record)
    try:
        if not owner.is_enrolled():
            accepted = messagebox.askyesno(
                "Set up JARVIS owner", "Enroll this Windows account as the JARVIS owner?", parent=root
            )
            if not accepted:
                return False
            owner.enroll_current_user()
        if not owner.is_current_owner():
            messagebox.showerror("JARVIS locked", "This Windows account is not the enrolled owner.", parent=root)
            return False
    except (ActivationError, OSError) as exc:
        messagebox.showerror("Activation error", str(exc), parent=root)
        return False

    code = OwnerCodeGate(settings.owner_code_record)
    if code.is_enrolled():
        supplied = simpledialog.askstring(
            "Activate JARVIS", "Enter your owner code for this session:", show="•", parent=root
        )
        if supplied is None:
            return False
        try:
            valid = code.verify(supplied)
        except ActivationError as exc:
            messagebox.showerror("Activation error", str(exc), parent=root)
            return False
        if not valid:
            messagebox.showerror("JARVIS locked", "That owner code is not correct.", parent=root)
        return valid

    first = simpledialog.askstring(
        "Create owner code", "Set a private 6–12 digit owner code:", show="•", parent=root
    )
    second = simpledialog.askstring("Confirm owner code", "Enter the code again:", show="•", parent=root)
    if first is None or second is None or first != second:
        messagebox.showerror("JARVIS setup", "The codes were cancelled or did not match.", parent=root)
        return False
    try:
        code.enroll(first)
        return True
    except ActivationError as exc:
        messagebox.showerror("JARVIS setup", str(exc), parent=root)
        return False


def _create_brain(
    settings: Settings,
) -> tuple[JarvisBrain, str, object | None, WorkflowScheduler]:
    files = WorkspaceFileTools(settings.workspace_dir)
    project = ProjectFileTools(
        settings.project_dir,
        settings.owner_record.parent / "proposals",
    )
    search = ComputerFileSearch(workspace=settings.workspace_dir)
    spotify = SpotifyConnector(
        client_id=os.environ.get("SPOTIFY_CLIENT_ID"),
        token_vault=WindowsDpapiTokenVault(settings.spotify_token_record),
    )
    gmail = GmailConnector(
        client_id=os.environ.get("GMAIL_CLIENT_ID"),
        client_secret=os.environ.get("GMAIL_CLIENT_SECRET"),
        token_vault=WindowsTokenVault(settings.owner_record.parent / "gmail_token.json", "Gmail"),
    )
    slack = SlackConnector(
        client_id=os.environ.get("SLACK_CLIENT_ID"),
        client_secret=os.environ.get("SLACK_CLIENT_SECRET"),
        token_vault=WindowsTokenVault(settings.owner_record.parent / "slack_token.json", "Slack"),
    )
    home_assistant = HomeAssistantConnector.from_environment()
    developer_mode = developer_mode_enabled()
    workflow_scheduler = WorkflowScheduler(settings.owner_record.parent / "workflows.json")
    registry = build_default_registry(
        files,
        project,
        search,
        spotify,
        gmail,
        slack,
        developer_mode=developer_mode,
        workflow_scheduler=workflow_scheduler,
        home_assistant=home_assistant,
    )
    conversation, status = create_conversation(registry, keep_unavailable_ollama=True)
    if developer_mode:
        status += " Developer-only tested patch proposals are enabled."
    if home_assistant is not None:
        status += " Home Assistant controls are configured."
    brain = JarvisBrain(
        registry=registry,
        policy=PermissionPolicy(),
        audit=AuditLogger(settings.audit_log),
        conversation=conversation,
    )
    return brain, status, conversation, workflow_scheduler


def _startup_shortcut_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "JARVIS.lnk"


def set_startup_enabled(enabled: bool) -> None:
    """Register or remove a per-user logon shortcut for the desktop app."""
    if os.name != "nt":
        raise OSError("Automatic sign-in launch is supported on Windows only.")
    target = _startup_shortcut_path()
    if not enabled:
        target.unlink(missing_ok=True)
        return
    settings = Settings.default()
    pythonw = settings.project_dir / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.is_file():
        raise FileNotFoundError(f"Virtual-environment pythonw.exe was not found: {pythonw}")
    script = settings.project_dir / "main.py"
    quote_vbs = lambda value: str(value).replace('"', '""')
    script_path = target.with_suffix(".vbs")
    vbs = (
        'Set shell = CreateObject("WScript.Shell")\r\n'
        f'Set link = shell.CreateShortcut("{quote_vbs(target)}")\r\n'
        f'link.TargetPath = "{quote_vbs(pythonw)}"\r\n'
        f'link.Arguments = """{quote_vbs(script)}"" --desktop"\r\n'
        f'link.WorkingDirectory = "{quote_vbs(settings.project_dir)}"\r\n'
        'link.Description = "JARVIS desktop assistant"\r\n'
        'link.Save\r\n'
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(vbs, encoding="utf-8")
    try:
        subprocess.run(
            [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cscript.exe"),
             "//Nologo", str(script_path)],
            check=True, capture_output=True, text=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError("Windows could not create the JARVIS sign-in shortcut.") from exc
    finally:
        script_path.unlink(missing_ok=True)


class JarvisDesktop:
    """A compact, always-on-top Windows companion window."""

    BG = "#0a101b"
    PANEL = "#111b2a"
    ACCENT = "#50d9f2"
    TEXT = "#e8f2ff"
    MUTED = "#8ea2bb"
    _SCREEN_QUESTION_PATTERNS = (
        re.compile(r"\bwhat\b.*\b(running|open|shown|visible)\b.*\b(desktop|screen)\b", re.I),
        re.compile(r"\bwhat\b.*\b(on|in)\s+(my\s+)?(desktop|screen)\b", re.I),
        re.compile(r"\b(describe|read|analyze|analyse)\s+(my\s+)?(desktop|screen)\b", re.I),
        re.compile(
            r"\b(fix|explain|help with|read|describe|check|analyze|analyse)\b.*"
            r"\b(on|in|from)\s+(my\s+)?(screen|display)\b",
            re.I,
        ),
        re.compile(r"\bwhat am i looking at\b", re.I),
    )

    def __init__(
        self,
        root: tk.Tk,
        settings: Settings,
        brain: JarvisBrain,
        status: str,
        conversation: object | None,
        workflow_scheduler: WorkflowScheduler,
    ) -> None:
        self.root = root
        self.tray_icon = None
        self._hotkey_handle = None
        self.hotkey_var = tk.BooleanVar(master=root, value=False)
        self.settings = settings
        self.brain = brain
        self.status = status
        self.conversation = conversation
        self.workflow_scheduler = workflow_scheduler
        self._workflow_shutdown = threading.Event()
        self._last_connectivity_status: str | None = None
        self._resume_wake_after_hotkey = False
        self.name = os.environ.get("JARVIS_OWNER_NAME", "Shourya").strip() or "Shourya"
        self.expanded = False
        self.busy = False
        self.wake_stop = threading.Event()
        self.wake_thread: threading.Thread | None = None
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._drag_origin_x = 0
        self._drag_origin_y = 0
        self._drag_moved = False
        self._compact_x = -1
        self._compact_y = -1
        self._avatar_animation_job: str | None = None
        self._avatar_orbit_dot: int | None = None
        self.speaker = PiperSpeaker(settings.voice_models_dir)
        self.transcriber = FasterWhisperTranscriber()
        self._setup_style()
        self._build_compact_avatar()
        self.root.protocol("WM_DELETE_WINDOW", self._quit)
        self.workflow_scheduler.start(self._execute_workflow, self._workflow_completed)
        self.root.after(250, self._welcome)
        self.root.after(1_000, self._refresh_connectivity_status)

    def _setup_style(self) -> None:
        self.root.title("JARVIS")
        self.root.configure(bg=self.BG)
        self.root.attributes("-topmost", True)
        self.root.resizable(False, False)
        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")
        self.style.configure("Jarvis.TButton", background=self.PANEL, foreground=self.TEXT,
                             bordercolor=self.ACCENT, padding=(9, 7), font=("Segoe UI", 9, "bold"))
        self.style.map("Jarvis.TButton", background=[("active", "#1b344a")])
        self.style.configure("Jarvis.TCheckbutton", background=self.PANEL, foreground=self.TEXT,
                             font=("Segoe UI", 9))

    def _position(self, width: int, height: int) -> None:
        self.root.update_idletasks()
        x = max(0, self.root.winfo_screenwidth() - width - 26)
        y = max(0, self.root.winfo_screenheight() - height - 70)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _build_compact_avatar(self) -> None:
        self.root.geometry("108x108")
        self.root.overrideredirect(True)
        if self._compact_x >= 0 and self._compact_y >= 0:
            x = max(0, min(self._compact_x, self.root.winfo_screenwidth() - 108))
            y = max(0, min(self._compact_y, self.root.winfo_screenheight() - 108))
            self.root.geometry(f"108x108+{x}+{y}")
        else:
            self._position(108, 108)
        canvas = tk.Canvas(self.root, width=104, height=104, bg=self.BG, highlightthickness=0, cursor="hand2")
        canvas.pack(padx=2, pady=2)
        avatar = self._load_avatar(104)
        if avatar is not None:
            canvas.create_image(52, 52, image=avatar)
        else:
            canvas.create_oval(4, 4, 100, 100, fill="#091522", outline="#2ce4ff", width=3)
            canvas.create_text(52, 52, text="JARVIS", fill="#9beaff", font=("Segoe UI Semibold", 12))
        canvas.create_arc(2, 4, 102, 100, start=25, extent=285, style="arc", outline="#63efff", width=2)
        canvas.create_arc(7, 9, 97, 95, start=205, extent=135, style="arc", outline="#799cff", width=1)
        self._avatar_orbit_dot = canvas.create_oval(0, 0, 7, 7, fill="#d5ffff", outline="#50d9f2")
        canvas.bind("<ButtonPress-1>", self._start_drag)
        canvas.bind("<B1-Motion>", self._move_drag)
        canvas.bind("<ButtonRelease-1>", self._finish_avatar_drag)
        canvas.bind("<Button-3>", lambda _event: self._quit())
        self.avatar_canvas = canvas
        self.avatar_photo = avatar
        self.root.bind("<Escape>", lambda _event: self._collapse())
        self._animate_avatar()

    def _animate_avatar(self) -> None:
        if self.expanded or self._avatar_orbit_dot is None:
            return
        phase = time.monotonic() * 1.2
        x = 52 + math.cos(phase) * 48
        y = 52 + math.sin(phase) * 45
        self.avatar_canvas.coords(self._avatar_orbit_dot, x - 3.5, y - 3.5, x + 3.5, y + 3.5)
        self._avatar_animation_job = self.root.after(40, self._animate_avatar)

    def _stop_avatar_animation(self) -> None:
        if self._avatar_animation_job is not None:
            self.root.after_cancel(self._avatar_animation_job)
            self._avatar_animation_job = None

    def _load_avatar(self, size: int) -> object | None:
        path = Path(__file__).resolve().parent / "assets" / "jarvis-avatar.png"
        if not path.is_file():
            return None
        try:
            from PIL import Image, ImageTk

            image = Image.open(path).convert("RGBA")
            image.thumbnail((size, size), Image.Resampling.LANCZOS)
            return ImageTk.PhotoImage(image)
        except (ImportError, OSError):
            try:
                return tk.PhotoImage(file=str(path))
            except tk.TclError:
                return None

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_moved = False
        self._drag_start_x = event.x_root
        self._drag_start_y = event.y_root
        self._drag_origin_x = self.root.winfo_x()
        self._drag_origin_y = self.root.winfo_y()

    def _move_drag(self, event: tk.Event) -> None:
        dx = event.x_root - self._drag_start_x
        dy = event.y_root - self._drag_start_y
        if abs(dx) + abs(dy) > 4:
            self._drag_moved = True
        x = self._drag_origin_x + dx
        y = self._drag_origin_y + dy
        width = self.root.winfo_width()
        height = self.root.winfo_height()
        x = max(0, min(x, self.root.winfo_screenwidth() - width))
        y = max(0, min(y, self.root.winfo_screenheight() - height))
        self.root.geometry(f"+{x}+{y}")
        self._compact_x = x
        self._compact_y = y

    def _finish_avatar_drag(self, _event: tk.Event) -> None:
        if not self._drag_moved:
            self._expand()

    def _bind_window_drag(self, widget: tk.Widget) -> None:
        widget.bind("<ButtonPress-1>", self._start_drag)
        widget.bind("<B1-Motion>", self._move_drag)

    def _expand(self) -> None:
        if self.expanded:
            return
        self.expanded = True
        self._stop_avatar_animation()
        compact_x = self.root.winfo_x()
        compact_y = self.root.winfo_y()
        if not self.root.overrideredirect():
            compact_x = self._compact_x if self._compact_x >= 0 else compact_x
            compact_y = self._compact_y if self._compact_y >= 0 else compact_y
        self.root.overrideredirect(True)
        for child in self.root.winfo_children():
            child.destroy()
        self.root.configure(bg=self.BG)
        shell = tk.Frame(self.root, bg=self.PANEL, highlightbackground=self.ACCENT, highlightthickness=1)
        shell.pack(fill="both", expand=True)
        header = tk.Frame(shell, bg=self.BG, height=65)
        header.pack(fill="x")
        header.pack_propagate(False)
        self._bind_window_drag(header)
        badge = tk.Canvas(header, width=50, height=52, bg=self.BG, highlightthickness=0)
        badge.pack(side="left", padx=(10, 6), pady=5)
        badge_avatar = self._load_avatar(46)
        if badge_avatar is not None:
            badge.create_image(25, 26, image=badge_avatar)
        else:
            badge.create_oval(3, 3, 47, 47, fill="#163e55", outline=self.ACCENT, width=2)
            badge.create_text(25, 26, text="J", fill="#bafaff", font=("Segoe UI Semibold", 14))
        self._bind_window_drag(badge)
        self.badge_avatar_photo = badge_avatar
        title = tk.Label(header, text="J.A.R.V.I.S.", bg=self.BG, fg=self.ACCENT,
                         font=("Segoe UI Semibold", 13))
        title.pack(side="left")
        self._bind_window_drag(title)
        ttk.Button(header, text="−", width=3, style="Jarvis.TButton", command=self._collapse).pack(side="right", padx=8)
        self.chat = tk.Text(shell, bg="#0d1724", fg=self.TEXT, insertbackground=self.ACCENT,
                            font=("Segoe UI", 10), wrap="word", state="disabled", relief="flat",
                            padx=10, pady=10)
        self.chat.pack(fill="both", expand=True, padx=10, pady=(10, 6))
        self.chat.tag_configure("user", foreground="#86e8ff", spacing1=8)
        self.chat.tag_configure("jarvis", foreground=self.TEXT, spacing1=8)
        self.chat.tag_configure("system", foreground=self.MUTED, spacing1=8)
        self.entry = tk.Entry(shell, bg="#18283a", fg=self.TEXT, insertbackground=self.ACCENT,
                              relief="flat", font=("Segoe UI", 10))
        self.entry.pack(fill="x", padx=10, pady=(0, 7), ipady=8)
        self.entry.bind("<Return>", lambda _event: self._send_text())
        controls = tk.Frame(shell, bg=self.PANEL)
        controls.pack(fill="x", padx=8, pady=(0, 8))
        for icon, label, command in (
            ("send", "SEND", self._send_text),
            ("mic", "MIC", self._mic_once),
            ("screen", "SCREEN", self._ask_about_screen),
            ("exit", "EXIT", self._quit),
        ):
            self._create_icon_button(controls, icon, label, command).pack(
                side="left", padx=3, pady=2, expand=True, fill="x"
            )
        ttk.Button(
            shell,
            text="Minimize to system tray",
            style="Jarvis.TButton",
            command=self._minimize_to_tray,
        ).pack(fill="x", padx=10, pady=(0, 7))
        ttk.Button(
            shell,
            text="Attach files",
            style="Jarvis.TButton",
            command=self._attach_files,
        ).pack(fill="x", padx=10, pady=(0, 8))
        self.listen_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(shell, text="Hands-free wake listening (Hey Jarvis)", variable=self.listen_var,
                        style="Jarvis.TCheckbutton", command=self._toggle_wake).pack(anchor="w", padx=12, pady=3)
        ttk.Checkbutton(
            shell,
            text="Global Ctrl+Space trigger (opt-in)",
            variable=self.hotkey_var,
            style="Jarvis.TCheckbutton",
            command=self._toggle_global_hotkey,
        ).pack(anchor="w", padx=12, pady=3)
        self.startup_var = tk.BooleanVar(value=_startup_shortcut_path().exists())
        ttk.Checkbutton(shell, text="Start with Windows", variable=self.startup_var,
                        style="Jarvis.TCheckbutton", command=self._toggle_startup).pack(anchor="w", padx=12, pady=(0, 8))
        x = max(0, min(compact_x, self.root.winfo_screenwidth() - 400))
        y = max(0, min(compact_y - 40, self.root.winfo_screenheight() - 620))
        self.root.geometry(f"400x620+{x}+{y}")
        self.entry.focus_set()
        self.expanded = True

    def _create_icon_button(
        self,
        parent: tk.Widget,
        icon: str,
        label: str,
        command: Callable[[], None],
    ) -> tk.Canvas:
        button = tk.Canvas(
            parent,
            width=84,
            height=58,
            bg="#142334",
            highlightthickness=1,
            highlightbackground="#29465c",
            cursor="hand2",
        )
        stroke = "#69eaff"
        if icon == "send":
            button.create_polygon(35, 9, 52, 18, 35, 27, 38, 19, 28, 18, fill=stroke, outline="")
            button.create_line(31, 18, 39, 18, fill="#e1fdff", width=2)
        elif icon == "mic":
            button.create_oval(37, 8, 47, 23, outline=stroke, width=2)
            button.create_arc(33, 12, 51, 29, start=190, extent=160, style="arc", outline=stroke, width=2)
            button.create_line(42, 27, 42, 32, fill=stroke, width=2)
            button.create_line(37, 32, 47, 32, fill=stroke, width=2)
        elif icon == "screen":
            button.create_rectangle(32, 9, 52, 24, outline=stroke, width=2)
            button.create_line(42, 24, 42, 29, fill=stroke, width=2)
            button.create_line(37, 30, 47, 30, fill=stroke, width=2)
        else:
            button.create_line(36, 10, 48, 22, fill=stroke, width=2)
            button.create_line(48, 10, 36, 22, fill=stroke, width=2)
        button.create_text(42, 44, text=label, fill=self.TEXT, font=("Segoe UI Semibold", 8))
        button.bind("<Button-1>", lambda _event: command())
        button.bind("<Enter>", lambda _event: button.configure(bg="#1b344a", highlightbackground=self.ACCENT))
        button.bind("<Leave>", lambda _event: button.configure(bg="#142334", highlightbackground="#29465c"))
        return button

    def _collapse(self) -> None:
        if not self.expanded:
            return
        self.expanded = False
        self._stop_avatar_animation()
        for child in self.root.winfo_children():
            child.destroy()
        self.root.overrideredirect(True)
        self._build_compact_avatar()

    def _welcome(self) -> None:
        greeting = f"Hello, {self.name}. JARVIS is active and ready."
        self._expand()
        self._append("JARVIS", f"{greeting}\n{self.status}", "jarvis")
        def speak_greeting() -> None:
            try:
                self.speaker.speak(greeting, ConversationLanguage.ENGLISH)
            except SpeechOutputError:
                pass
        threading.Thread(target=speak_greeting, daemon=True, name="jarvis-greeting").start()
        self.root.after(1_500, self._enable_handsfree_on_start)
        self.root.after(7000, self._collapse)

    def _enable_handsfree_on_start(self) -> None:
        if self.conversation is None or not self.expanded:
            return
        self.listen_var.set(True)
        self._toggle_wake()

    def _append(self, speaker: str, message: str, tag: str) -> None:
        if not self.expanded:
            self._expand()
        self.chat.configure(state="normal")
        self.chat.insert("end", f"{speaker}: {message}\n\n", tag)
        self.chat.see("end")
        self.chat.configure(state="disabled")

    def _send_text(self) -> None:
        text = self.entry.get().strip()
        if not text or self.busy:
            return
        self.entry.delete(0, "end")
        self._append("You", text, "user")
        self._run_request(text, None)

    def _run_request(
        self,
        text: str,
        language: ConversationLanguage | None,
        *,
        screen_approved: bool = False,
    ) -> None:
        self.busy = True
        def work() -> None:
            try:
                response = self._respond_to_user(
                    text,
                    language,
                    confirm_action=lambda tool, args: self._request_approval(tool, args),
                    screen_approved=screen_approved,
                )
                self.root.after(0, lambda: self._append("JARVIS", response, "jarvis"))
                if language is not None:
                    detected = language
                else:
                    detected = ConversationLanguage.from_text(text)
                try:
                    self.speaker.speak(speech_friendly_response(response, detected), detected)
                except SpeechOutputError:
                    pass
            except Exception as exc:
                self.root.after(0, lambda error=str(exc): self._append("JARVIS", f"I ran into an error: {error}", "system"))
            finally:
                self.root.after(0, self._clear_busy)
        threading.Thread(target=work, daemon=True, name="jarvis-request").start()

    @classmethod
    def _is_screen_question(cls, text: str) -> bool:
        return any(pattern.search(text) for pattern in cls._SCREEN_QUESTION_PATTERNS)

    def _respond_to_user(
        self,
        text: str,
        language: ConversationLanguage | None,
        *,
        confirm_action,
        screen_approved: bool = False,
    ) -> str:
        if screen_approved or self._is_screen_question(text):
            return self._answer_about_screen(text, language, approved=screen_approved)
        return self.brain.respond(text, language=language, confirm_action=confirm_action)

    def _attach_files(self) -> None:
        if self.busy:
            return
        if self.conversation is None:
            messagebox.showinfo(
                "File questions unavailable",
                "File questions need a configured conversation backend.",
                parent=self.root,
            )
            return
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="Choose files to share with JARVIS",
            filetypes=[
                ("Supported documents", "*.txt *.md *.csv *.json *.py *.yaml *.yml *.toml *.ini *.log *.pdf *.docx"),
                ("All files", "*.*"),
            ],
        )
        if not paths:
            return
        if len(paths) > DocumentContext.MAX_FILES:
            messagebox.showerror(
                "Could not attach files",
                f"Choose no more than {DocumentContext.MAX_FILES} files.",
                parent=self.root,
            )
            return
        question = simpledialog.askstring(
            "Ask about files",
            "What would you like to know about the selected files?",
            parent=self.root,
        )
        if not question or not question.strip():
            return
        names_text = ", ".join(Path(path).name for path in paths)
        if not messagebox.askyesno(
            "Share selected files",
            f"JARVIS will read the selected files and send their extracted text to the configured "
            f"conversation backend ({self.status}) with your question. Continue?",
            parent=self.root,
        ):
            return
        self._append("You", f"[Selected files: {names_text}] {question.strip()}", "user")
        self.busy = True

        def work() -> None:
            try:
                context, _names = DocumentContext().read(paths)
                response = self.brain.respond(
                    question.strip(),
                    language=ConversationLanguage.from_text(question),
                    confirm_action=lambda tool, args: self._request_approval(
                        tool, args
                    ),
                    context=context,
                )
                self.root.after(0, lambda: self._append("JARVIS", response, "jarvis"))
                try:
                    speech_language = ConversationLanguage.from_text(question)
                    self.speaker.speak(
                        speech_friendly_response(response, speech_language),
                        speech_language,
                    )
                except SpeechOutputError:
                    pass
            except Exception as exc:
                self.root.after(
                    0,
                    lambda error=str(exc): self._append(
                        "JARVIS", f"I couldn't analyze the selected files: {error}", "system"
                    ),
                )
            finally:
                self.root.after(0, self._clear_busy)

        threading.Thread(target=work, daemon=True, name="jarvis-file-question").start()

    def _answer_about_screen(
        self,
        question: str,
        language: ConversationLanguage | None,
        *,
        approved: bool,
    ) -> str:
        if self.conversation is None or not hasattr(self.conversation, "respond_with_image"):
            return "Screen analysis is unavailable; no screen was captured."
        if not approved:
            decision = threading.Event()
            accepted = {"value": False}
            def ask_permission() -> None:
                accepted["value"] = messagebox.askyesno(
                    "Share current screen",
                    "Capture the current screen once and send it to "
                    f"{self._screen_destination()} for this question?",
                    parent=self.root,
                )
                decision.set()
            self.root.after(0, ask_permission)
            decision.wait()
            if not accepted["value"]:
                return "I didn't capture the screen. What else can I help you with?"

        hidden = threading.Event()
        self.root.after(0, lambda: (self.root.withdraw(), hidden.set()))
        if not hidden.wait(timeout=5):
            return "I couldn't temporarily hide the JARVIS window, so I didn't capture the screen."
        try:
            time.sleep(0.4)
            image = capture_screen_jpeg()
            selected_language = language or ConversationLanguage.from_text(question)
            return self.conversation.respond_with_image(question, image, selected_language)
        except Exception as exc:
            return f"I couldn't analyze the screen: {exc}"
        finally:
            self.root.after(0, self.root.deiconify)

    def _screen_destination(self) -> str:
        destination = getattr(self.conversation, "image_destination", None)
        if callable(destination):
            return destination()
        return f"the configured conversation backend ({self.status})"

    def _refresh_connectivity_status(self) -> None:
        if self._workflow_shutdown.is_set():
            return
        status = getattr(self.conversation, "connectivity_status", None)
        if isinstance(status, str) and status != self._last_connectivity_status:
            self._last_connectivity_status = status
            if self.expanded:
                self._append("JARVIS", status, "system")
        self.root.after(5_000, self._refresh_connectivity_status)

    def _clear_busy(self) -> None:
        self.busy = False
        if self._resume_wake_after_hotkey:
            self._resume_wake_after_hotkey = False
            self.root.after(250, self._resume_wake_after_hotkey_turn)

    def _resume_wake_after_hotkey_turn(self) -> None:
        if self._workflow_shutdown.is_set() or self.conversation is None:
            return
        self.listen_var.set(True)
        self._toggle_wake()

    def _request_approval(
        self,
        tool: Tool,
        arguments: ToolArguments,
    ) -> bool:
        event = threading.Event()
        decision = {"approved": False}
        def ask() -> None:
            if self._workflow_shutdown.is_set():
                event.set()
                return
            details = "\n".join(f"{key}: {value}" for key, value in arguments.items())
            if tool.name == "read_clipboard":
                details = (
                    "Read up to 4,000 characters from the clipboard and share them with "
                    f"the configured conversation backend ({self.status})."
                )
            elif tool.name == "inspect_active_window":
                details = (
                    "Share the active window title and visible control names with the "
                    f"configured conversation backend ({self.status}); field contents are not read."
                )
            elif tool.name == "connect_gmail":
                details = f"Requested account scopes: {GmailConnector.SCOPES}"
            elif tool.name == "connect_slack":
                details = f"Requested account scope: {SlackConnector.SCOPES}"
            if tool.name == "update_project_file":
                details = (
                    f"Target file: {arguments['path']}\n"
                    "The live project will not be changed. Tests run on a temporary copy; "
                    "the diff is withheld until they pass."
                )
            if tool.risk_level == RiskLevel.SENSITIVE:
                if tool.name in {"delete_file", "delete_personal_file"}:
                    decision["approved"] = messagebox.askyesno(
                        "Permanently delete this file?", f"{details}\n\nThis cannot be undone. Continue?",
                        parent=self.root,
                    )
                elif tool.name == "update_project_file":
                    typed = simpledialog.askstring(
                        "Generate tested patch",
                        f"{details}\n\nTests execute as your Windows account and are not a security sandbox.\n\n"
                        "Type PROPOSE to continue:",
                        parent=self.root,
                    )
                    decision["approved"] = typed == "PROPOSE"
                else:
                    typed = simpledialog.askstring(
                        "Sensitive JARVIS action", f"{tool.description}\n\n{details}\n\nType DELETE to continue:",
                        parent=self.root,
                    )
                    decision["approved"] = typed == "DELETE"
            else:
                decision["approved"] = messagebox.askyesno(
                    "Approve JARVIS action", f"{tool.description}\n\n{details}\n\nContinue?",
                    parent=self.root,
                )
            event.set()
        self.root.after(0, ask)
        while not event.wait(0.1):
            if self._workflow_shutdown.is_set():
                return False
        return decision["approved"]

    def _execute_workflow(self, workflow: Workflow) -> str:
        responses: list[str] = []
        for index, step in enumerate(workflow.steps, start=1):
            if self._workflow_shutdown.is_set():
                return "Workflow failed safely: desktop session is shutting down."
            decision: list[bool] = []

            def confirm(tool: Tool, arguments: ToolArguments) -> bool:
                approved = self._request_approval(
                    tool,
                    arguments,
                )
                decision.append(approved)
                return approved

            response = self.brain.respond(
                step,
                language=ConversationLanguage.from_text(step),
                confirm_action=confirm,
            )
            if decision and not decision[-1]:
                return f"Workflow failed safely: approval denied at step {index}."
            responses.append(f"Step {index}: {response}")
        return "\n".join(responses)

    def _workflow_completed(self, workflow: Workflow, result: str) -> None:
        try:
            self.root.after(
                0,
                lambda: self._append(
                    "Workflow",
                    f"{workflow.name}: {result[:1_200]}",
                    "system",
                ),
            )
        except tk.TclError:
            if not self._workflow_shutdown.is_set():
                raise

    def _mic_once(self) -> None:
        if self.busy:
            return
        self.busy = True
        self._append("JARVIS", "Listening; speak, then pause (up to eight seconds)…", "system")
        def work() -> None:
            try:
                clip = MicrophoneRecorder().record_until_silence(max_duration_seconds=8)
                result = self.transcriber.transcribe(clip)
                if result.text:
                    self.root.after(0, lambda: self._append("You", result.text, "user"))
                    response = self._respond_to_user(
                        result.text,
                        result.language,
                        confirm_action=lambda tool, args: self._request_approval(tool, args),
                    )
                    self.root.after(0, lambda: self._append("JARVIS", response, "jarvis"))
                    self.speaker.speak(
                        speech_friendly_response(response, result.language),
                        result.language,
                    )
                else:
                    self.root.after(0, lambda: self._append("JARVIS", "I didn't hear that clearly. Try again.", "system"))
            except (AudioInputError, TranscriptionError, SpeechOutputError) as exc:
                self.root.after(0, lambda error=str(exc): self._append("JARVIS", error, "system"))
            finally:
                self.root.after(0, self._clear_busy)
        threading.Thread(target=work, daemon=True, name="jarvis-microphone").start()

    def _toggle_wake(self) -> None:
        if self.listen_var.get():
            if self.conversation is None:
                self.listen_var.set(False)
                messagebox.showinfo("Hands-free unavailable", self.status, parent=self.root)
                return
            self.wake_stop.clear()
            self.wake_thread = threading.Thread(target=self._wake_loop, daemon=True, name="jarvis-wake")
            self.wake_thread.start()
            self._append("JARVIS", 'Hands-free is active. Say "Hey Jarvis", pause, then speak.', "system")
        else:
            self.wake_stop.set()
            self._append("JARVIS", "Wake listening stopped.", "system")

    def _wake_loop(self) -> None:
        listener = WakeWordListener()
        session = None
        try:
            from voice.session import VoiceSession
            session = VoiceSession(lambda text, language: self._respond_to_user(
                text,
                language,
                confirm_action=lambda tool, args: self._request_approval(tool, args)))
            while not self.wake_stop.is_set():
                activated = listener.wait_for_activation(self.wake_stop)
                if not activated or self.wake_stop.is_set():
                    break
                turn = session.run_once(8)
                if turn.transcript:
                    self.root.after(0, lambda t=turn.transcript: self._append("You", t, "user"))
                self.root.after(0, lambda t=turn.response: self._append("JARVIS", t, "jarvis"))
        except (WakeWordError, AudioInputError, TranscriptionError, SpeechOutputError) as exc:
            self.root.after(0, lambda error=str(exc): self._wake_failed(error))
        finally:
            if session is not None:
                session.close()

    def _wake_failed(self, error: str) -> None:
        self.listen_var.set(False)
        self._append("JARVIS", f"Wake listening stopped: {error}", "system")

    def _ask_about_screen(self) -> None:
        if self.conversation is None or not hasattr(self.conversation, "respond_with_image"):
            messagebox.showinfo("Screen help unavailable", "Screen analysis is unavailable.", parent=self.root)
            return
        if not messagebox.askyesno(
            "Share current screen",
            f"Capture the current screen once and send it to {self._screen_destination()} for analysis?",
            parent=self.root,
        ):
            return
        question = simpledialog.askstring("Ask about screen", "What would you like help with?", parent=self.root)
        if not question:
            return
        self._append("You", f"[Screen shared for this question] {question}", "user")
        self._run_request(question, None, screen_approved=True)

    def _toggle_startup(self) -> None:
        try:
            set_startup_enabled(self.startup_var.get())
        except (OSError, ValueError) as exc:
            self.startup_var.set(_startup_shortcut_path().exists())
            messagebox.showerror("Startup setting failed", str(exc), parent=self.root)

    def _toggle_global_hotkey(self) -> None:
        if self.hotkey_var.get():
            try:
                import keyboard

                self._hotkey_handle = keyboard.add_hotkey(
                    "ctrl+space",
                    self._global_hotkey_pressed,
                    suppress=False,
                )
            except (ImportError, OSError, RuntimeError) as exc:
                self.hotkey_var.set(False)
                messagebox.showerror(
                    "Global shortcut unavailable",
                    f"Could not register Ctrl+Space: {exc}\n"
                    'Install the optional desktop packages with: .\\.venv\\Scripts\\python.exe '
                    '-m pip install -e ".[desktop]"',
                    parent=self.root,
                )
        elif self._hotkey_handle is not None:
            import keyboard

            keyboard.remove_hotkey(self._hotkey_handle)
            self._hotkey_handle = None

    def _global_hotkey_pressed(self) -> None:
        try:
            self.root.after(0, self._activate_from_hotkey)
        except tk.TclError:
            if not self._workflow_shutdown.is_set():
                raise

    def _activate_from_hotkey(self) -> None:
        self.root.deiconify()
        if not self.expanded:
            self._expand()
        self.root.lift()
        if self.busy:
            self._append("JARVIS", "JARVIS is already handling a request.", "system")
            return
        if self.listen_var.get():
            self._append("JARVIS", "Pausing wake listening for this Ctrl+Space turn.", "system")
            self._resume_wake_after_hotkey = True
            self.listen_var.set(False)
            self.wake_stop.set()
            self._wait_for_wake_before_hotkey()
            return
        self._mic_once()

    def _wait_for_wake_before_hotkey(self) -> None:
        if self.wake_thread is not None and self.wake_thread.is_alive():
            self.root.after(100, self._wait_for_wake_before_hotkey)
            return
        self.wake_thread = None
        self._mic_once()

    def _minimize_to_tray(self) -> None:
        if self.tray_icon is None:
            try:
                import pystray
                from PIL import Image

                avatar_path = Path(__file__).resolve().parent / "assets" / "jarvis-avatar.png"
                if avatar_path.is_file():
                    image = Image.open(avatar_path).convert("RGBA").resize((64, 64))
                else:
                    image = Image.new("RGBA", (64, 64), "#163e55")
                menu = pystray.Menu(
                    pystray.MenuItem(
                        "Show JARVIS",
                        lambda _icon, _item: self.root.after(0, self._restore_from_tray),
                    ),
                    pystray.MenuItem(
                        "Quit",
                        lambda _icon, _item: self.root.after(0, self._quit),
                    ),
                )
                self.tray_icon = pystray.Icon("jarvis", image, "JARVIS", menu)
                self.tray_icon.run_detached()
            except (ImportError, OSError, RuntimeError) as exc:
                self.tray_icon = None
                messagebox.showerror(
                    "System tray unavailable",
                    f"Could not create a tray icon: {exc}\n"
                    'Install the optional desktop packages with: .\\.venv\\Scripts\\python.exe '
                    '-m pip install -e ".[desktop]"',
                    parent=self.root,
                )
                return
        self.root.withdraw()

    def _restore_from_tray(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _quit(self) -> None:
        self._workflow_shutdown.set()
        self.workflow_scheduler.stop(timeout=2.0)
        self.wake_stop.set()
        if self._hotkey_handle is not None:
            import keyboard

            keyboard.remove_hotkey(self._hotkey_handle)
            self._hotkey_handle = None
        if self.tray_icon is not None:
            self.tray_icon.stop()
            self.tray_icon = None
        try:
            self.speaker.close()
        finally:
            try:
                close_conversation = getattr(self.conversation, "close", None)
                if callable(close_conversation):
                    close_conversation()
            finally:
                self.root.destroy()


def run_desktop() -> None:
    if os.name != "nt":
        raise OSError("The JARVIS desktop companion currently targets Windows.")
    _load_environment()
    root = tk.Tk()
    root.withdraw()
    settings = Settings.default()
    if not _authorize(root, settings):
        root.destroy()
        return
    brain, status, conversation, workflow_scheduler = _create_brain(settings)
    root.deiconify()
    JarvisDesktop(root, settings, brain, status, conversation, workflow_scheduler)
    root.mainloop()
