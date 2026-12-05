"""python3 -m personal build|serve|publish|deploy|telegram-preview"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "serve"
    rest = args[1:]
    if command == "build":
        from personal.build import main as build_main
        build_main(rest)
        return
    if command == "serve":
        from personal.serve import main as serve_main
        serve_main()
        return
    if command == "publish":
        from personal.publish import main as publish_main
        publish_main(rest)
        return
    if command == "deploy":
        from personal.deploy_check import deploy
        raise SystemExit(deploy())
    if command == "secret":
        from personal.deploy_check import put_password_secret
        raise SystemExit(put_password_secret())
    if command == "telegram-preview":
        from personal.build import repo_root
        from personal.catalogue import build_snapshot
        from personal.telegram_report import render
        snapshot = build_snapshot(repo_root())
        print(render(snapshot))
        print("\n（只印出待發稿，沒有發送。）")
        return
    print(
        "用法：python3 -m personal build [--network] | serve | publish [--dry-run] | deploy | secret | telegram-preview",
        file=sys.stderr,
    )
    raise SystemExit(2)


if __name__ == "__main__":
    main()
