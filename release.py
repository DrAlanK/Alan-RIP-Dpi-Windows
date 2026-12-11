import base64
import getpass
import os
import subprocess
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = "https://github.com/DrAlanK/Alan-RIP-Dpi-Windows.git"
DEFAULT_BRANCH = "main"
DEFAULT_TAG = "v1.8.0"
DEFAULT_COMMIT_MSG = "Release v1.8.0: Glassmorphism UI, Pro IP/DNS Scanners, FinalMask & Windows Installer"


def run_git(args: list, extra_auth_b64: str = "", check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["git"]
    if extra_auth_b64:
        cmd += [
            "-c", "credential.helper=",
            "-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {extra_auth_b64}",
        ]
    cmd += args
    res = subprocess.run(
        cmd,
        cwd=BASE_DIR,
        text=True,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"git {' '.join(args)} failed:\n{err}")
    return res


def ensure_clean_gitignore() -> None:
    gi_path = os.path.join(BASE_DIR, ".gitignore")
    existing = open(gi_path, "r", encoding="utf-8-sig").read() if os.path.isfile(gi_path) else ""
    rules = [
        "push_to_github.py",
        "__pycache__/",
        "*.py[cod]",
        "build/",
        "dist/",
        "installer/output/",
        "configs/*.json",
        "configs/*.log",
        "configs/subnets_cache.txt",
        "bin/*.exe",
        "bin/*.dll",
        "bin/*.dat",
        "Alan_Audit_Sources/",
        "Alan_Audit_Sources.zip",
        "patch.py",
        "patch2.py",
    ]
    missing = [r for r in rules if r not in existing]
    if missing:
        sep = "\n" if existing and not existing.endswith("\n") else ""
        with open(gi_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(existing + sep + "# Auto-ignored before GitHub push\n" + "\n".join(missing) + "\n")
        print(f"[OK] Updated .gitignore (+{len(missing)} rule(s); bin/ binaries will be fetched fresh by Actions).")


def remove_tracked_ignored_files() -> None:
    """Untracks local configs, caches, or heavy bin/ binaries if previously committed."""
    for target in ("push_to_github.py", "configs", "bin", "dist", "build", "installer/output"):
        run_git(["rm", "-r", "--cached", "--ignore-unmatch", target], check=False)


def main() -> None:
    print("=== Alan-RIP-Dpi GitHub Token Publisher ===")

    repo_url = input(f"Repository URL [{DEFAULT_REPO}]: ").strip() or DEFAULT_REPO
    branch = input(f"Branch [{DEFAULT_BRANCH}]: ").strip() or DEFAULT_BRANCH
    tag = input(f"Release Tag (leave empty to skip) [{DEFAULT_TAG}]: ").strip()
    if tag == "":
        use_def = input(f"Use default tag '{DEFAULT_TAG}'? [Y/n]: ").strip().lower()
        tag = DEFAULT_TAG if use_def in ("", "y", "yes") else ""
    commit_msg = input(f"Commit message [{DEFAULT_COMMIT_MSG}]: ").strip() or DEFAULT_COMMIT_MSG

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if not token:
        token = getpass.getpass("GitHub Token (hidden input): ").strip()
    if not token:
        print("[ERROR] Empty token. Aborted.")
        sys.exit(1)

    auth_b64 = base64.b64encode(f"x-access-token:{token}".encode("utf-8")).decode("ascii")

    # 1. Ensure git repo exists & identity is configured
    if not os.path.isdir(os.path.join(BASE_DIR, ".git")):
        run_git(["init"])
        print("[OK] Initialized new git repository.")

    if not run_git(["config", "user.name"], check=False).stdout.strip():
        run_git(["config", "user.name", "DrAlanK"])
    if not run_git(["config", "user.email"], check=False).stdout.strip():
        run_git(["config", "user.email", "DrAlanK@users.noreply.github.com"])

    # Always keep remote URL clean (no token stored on disk)
    clean_url = repo_url
    if "@" in clean_url and clean_url.startswith("https://"):
        clean_url = "https://" + clean_url.split("@", 1)[1]

    rem_chk = run_git(["remote", "get-url", "origin"], check=False)
    if rem_chk.returncode == 0:
        run_git(["remote", "set-url", "origin", clean_url])
    else:
        run_git(["remote", "add", "origin", clean_url])

    # Switch/rename branch cleanly
    run_git(["branch", "-M", branch], check=False)

    # 2. Clean .gitignore & stage files
    ensure_clean_gitignore()
    remove_tracked_ignored_files()
    run_git(["add", "-A"])

    # Check if any file > 50MB got staged accidentally
    staged_list = run_git(["diff", "--cached", "--name-only"]).stdout.splitlines()
    for rel_f in staged_list:
        fp = os.path.join(BASE_DIR, rel_f)
        if os.path.isfile(fp) and os.path.getsize(fp) > 50 * 1024 * 1024:
            print(f"[WARN] Large file (>50MB) staged: {rel_f} ({os.path.getsize(fp) / (1024*1024):.1f} MB)")

    status_out = run_git(["status", "--porcelain"]).stdout.strip()
    if status_out:
        run_git(["commit", "-m", commit_msg])
        print(f"[OK] Committed changes to '{branch}'.")
    else:
        print("[INFO] Working tree clean; pushing existing commits.")

    # 3. Push branch using in-memory token header
    print(f"[RUN] Pushing branch '{branch}' to {clean_url} ...")
    res = run_git(["push", "-u", "origin", branch], extra_auth_b64=auth_b64, check=False)
    if res.returncode != 0:
        err_txt = (res.stderr or res.stdout or "").strip()
        if "workflow" in err_txt.lower() and "scope" in err_txt.lower():
            print("[ERROR] Your GitHub token lacks the 'workflow' permission needed to push .github/workflows/release.yml.")
            print("        Enable 'workflow' scope (Classic PAT) or 'Workflows: Read and write' (Fine-grained PAT) and retry.")
            sys.exit(1)
        if "rejected" in err_txt.lower() or "non-fast-forward" in err_txt.lower() or "fetch first" in err_txt.lower():
            print(f"[WARN] Remote '{branch}' has divergent history:\n{err_txt}")
            ans = input("Force-push local branch to overwrite remote? [y/N]: ").strip().lower()
            if ans in ("y", "yes"):
                run_git(["push", "-u", "--force", "origin", branch], extra_auth_b64=auth_b64)
            else:
                print("[INFO] Aborted push.")
                sys.exit(1)
        else:
            print(f"[ERROR] Push failed:\n{err_txt}")
            sys.exit(1)
    print(f"[OK] Branch '{branch}' pushed successfully.")

    # 4. Create & push release tag to trigger GitHub Actions build
    if tag:
        run_git(["tag", "-f", tag])
        print(f"[RUN] Pushing tag '{tag}' ...")
        run_git(["push", "--force", "origin", f"refs/tags/{tag}"], extra_auth_b64=auth_b64)
        print(f"[OK] Tag '{tag}' pushed successfully.")

    actions_url = clean_url.removesuffix(".git") + "/actions"
    print("\n=== DONE ===")
    print(f"Monitor build & release at: {actions_url}")


if __name__ == "__main__":
    main()