"""Command-line interface for the cluster knowledge base."""
import argparse
from datetime import datetime, timezone
import json
import os
import sys

from .engine import QUESTIONS, evaluate
from .v2 import QUESTIONS as V2_QUESTIONS, evaluate_v2


def utc_timestamp(raw):
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(timezone.utc)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Укажите ISO 8601 с часовым поясом.") from exc


def main():
    parser = argparse.ArgumentParser(description="База знаний мониторинга кластера")
    parser.add_argument("question", choices=(*QUESTIONS, *V2_QUESTIONS, "all"))
    parser.add_argument("--node", help="hostname узла")
    parser.add_argument("--at", type=utc_timestamp, help="момент снимка ISO 8601")
    parser.add_argument("--v2", help="каталог с результатами group-rbi2-v1 в NDJSON")
    parser.add_argument("--demo-profile", action="store_true", help="явно включить учебный предел")
    parser.add_argument("--format", choices=("json", "text", "html"), default="json",
                        help="формат вывода")
    args = parser.parse_args()
    combined = args.question == "all" and args.v2 and args.node and args.at and args.format != "json"
    if args.question in V2_QUESTIONS or (args.question == "all" and args.v2 and not combined):
        if not args.v2 or args.node or args.at or args.demo_profile:
            parser.error("Для вопросов V2 укажите --v2 без параметров PostgreSQL.")
        questions = V2_QUESTIONS if args.question == "all" else (args.question,)
        try:
            answers = evaluate_v2(args.v2, questions)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.error(f"Ошибка чтения результатов V2: {exc}")
        return output(answers, args)

    if not args.node or not args.at or (args.v2 and not combined):
        parser.error("Для вопросов PostgreSQL укажите --node и --at.")

    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.error("Задайте DATABASE_URL для подключения к PostgreSQL.")
    import psycopg
    from .db import read_snapshot

    try:
        data = read_snapshot(dsn, args.node, args.at)
    except psycopg.OperationalError:
        print("Ошибка подключения к PostgreSQL. Проверьте DATABASE_URL и доступность сервера.", file=sys.stderr)
        return 2
    except psycopg.Error as exc:
        print(f"Ошибка чтения схемы project (SQLSTATE {exc.sqlstate or 'unknown'}).", file=sys.stderr)
        return 2
    questions = QUESTIONS if args.question == "all" else [args.question]
    answers = evaluate(data, questions, args.at.isoformat(), args.demo_profile, args.node)
    if combined:
        try:
            answers.extend(evaluate_v2(args.v2, V2_QUESTIONS))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.error(f"Ошибка чтения результатов V2: {exc}")
    return output(answers, args)


def output(answers, args):
    if args.format == "json":
        print(json.dumps(answers if args.question == "all" else answers[0],
                         ensure_ascii=False, indent=2, default=str))
    else:
        from .report import render_html, render_text

        sys.stdout.reconfigure(encoding="utf-8")
        print((render_html if args.format == "html" else render_text)(answers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
