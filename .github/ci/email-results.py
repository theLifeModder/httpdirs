"""Send the full test results for a completed GitHub Actions run."""
from email.message import EmailMessage
import os
from pathlib import Path
import smtplib
import ssl


def main():
    required = ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_TO")
    missing = [name for name in required if not os.environ.get(name)]
    if missing:
        raise SystemExit("Configure GitHub Actions secrets: " + ", ".join(missing))

    test = os.environ["TEST_RESULT"]
    release = os.environ["RELEASE_RESULT"]
    run = f'{os.environ["GITHUB_SERVER_URL"]}/{os.environ["GITHUB_REPOSITORY"]}/actions/runs/{os.environ["GITHUB_RUN_ID"]}'
    message = EmailMessage()
    message["Subject"] = f"httpdirs CI: tests {test}, release {release}"
    message["From"] = os.environ["SMTP_FROM"]
    message["To"] = os.environ["SMTP_TO"]
    message.set_content(
        f"Tests: {test}\nRelease: {release}\n"
        f"Release URL: {os.environ.get('RELEASE_URL') or 'None'}\n"
        f"Commit: {os.environ['GITHUB_SHA']}\nRun and artifacts: {run}\n"
        "Available per-test and Android results are attached. A missing report means "
        "the corresponding step did not produce one.\n"
    )
    for name in ("pytest.xml", "coverage.xml", "pytest.log", "android-test.log"):
        path = Path("results") / name
        if path.is_file() and path.stat().st_size <= 1_000_000:
            message.add_attachment(path.read_bytes(), maintype="application",
                                   subtype="octet-stream", filename=name)

    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    context = ssl.create_default_context()
    if port == 465:
        connection = smtplib.SMTP_SSL(host, port, context=context, timeout=20)
    else:
        connection = smtplib.SMTP(host, port, timeout=20)
    with connection:
        if port != 465:
            connection.starttls(context=context)
        connection.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        connection.send_message(message)


if __name__ == "__main__":
    main()
