"""Answer a side question in a separate conversation without writing project state."""

from contextlib import ExitStack

from core.attachments import resolve_references
from core.config import get_setting
from core.work import held
from drivers.auto import AutoDriver, CDPConnectionError
from drivers.browser import BrowserError
from drivers.cdp import AutoTurnError
from drivers.semi import SemiDriver
from drivers.targets import PROVIDER_PAGES


def _project_summary(project_dir):
    path = project_dir / ".graft" / "GRAFT.md"
    try:
        content = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "No project summary has been saved yet."
    _, marker, summary = content.partition("## [SPEC]")
    if not marker:
        return "No project summary has been saved yet."
    return (marker + summary)[:16000]


def answer_btw(commands, question, control):
    question, images = resolve_references(commands.project_dir, question)
    prompt = ("Answer the following side question directly in prose. Treat the project notes and file excerpts as "
              "reference material. Do not issue GRAFT actions or update the project.\n\n"
              f"## Project notes\n{_project_summary(commands.project_dir)}\n\n## Side question\n{question}")
    settings_mode = get_setting("mode")
    if settings_mode == "auto":
        try:
            commands.browser.ensure_browser_running()
            provider = get_setting("provider")
            url = PROVIDER_PAGES[provider][0]
            with ExitStack() as connections:
                with held(commands.auto_input, control):
                    target = connections.enter_context(commands.browser.side_tab(get_setting("cdp_port"), url))
                    driver = connections.enter_context(AutoDriver(target_id=target, checkpoint=control.checkpoint,
                                                                  progress=commands.log.write, clock=control.clock,
                                                                  project_dir=commands.project_dir))
                    driver.page_command("Runtime.evaluate", expression="window.name = document.title = 'GRAFT-BTW'", returnByValue=True)
                    driver.attach_images(images)
                    driver.send_prompt(prompt)
                response = driver.receive_response(prefer_code=False)
        except AutoTurnError as error:
            commands.bugs.failure("CDP", error, details=error.diagnostics)
            raise
        except (BrowserError, CDPConnectionError) as error:
            commands.bugs.failure("CDP", error)
            commands.log.write(f"[BTW] CDP fallback: {error}")
            commands.notify(f"Warning: GRAFT-BTW is using the clipboard: {error}")
            response = _clipboard_answer(commands, prompt, images, control)
    else:
        response = _clipboard_answer(commands, prompt, images, control)

    commands.log.write("[GRAFT-BTW] Answer delivered")
    commands.notify(f"[GRAFT-BTW]\n{response}")


def _clipboard_answer(commands, prompt, images, control):
    driver = SemiDriver(commands.project_dir, commands=commands, control=control, label="GRAFT-BTW")
    with driver.clipboard_access():
        driver.attach_images(images)
        driver.send_prompt(prompt)
        return driver.receive_response()
