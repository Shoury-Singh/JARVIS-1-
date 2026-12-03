"""Start the JARVIS command-line assistant."""

from core.brain import JarvisBrain
from config.settings import Settings
from security.audit import AuditLogger
from security.permissions import PermissionPolicy
from tools.registry import build_default_registry


def main() -> None:
    settings = Settings.default()
    registry = build_default_registry()
    policy = PermissionPolicy()
    audit = AuditLogger(settings.audit_log)
    brain = JarvisBrain(registry=registry, policy=policy, audit=audit)

    print("JARVIS is ready. Type 'help' for available commands or 'exit' to quit.")
    print(f"Local audit log: {settings.audit_log}")
    while True:
        try:
            request = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nJARVIS: Session ended.")
            break

        if request.lower() in {"exit", "quit"}:
            print("JARVIS: Goodbye.")
            break
        if not request:
            continue

        print(f"JARVIS: {brain.respond(request)}")


if __name__ == "__main__":
    main()
