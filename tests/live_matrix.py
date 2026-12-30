from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from app.extractors import ExtractError, parse_media


def main() -> int:
    raw = os.environ.get("CLIPFETCH_LIVE_LINKS", "") or "\n".join(sys.argv[1:])
    links = [line.strip() for line in raw.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not links:
        print("No links supplied. Set CLIPFETCH_LIVE_LINKS or pass links as arguments.")
        return 2
    results = []
    for link in links[:20]:
        try:
            parsed = parse_media(link)
            results.append(
                {
                    "input": link,
                    "status": "ok",
                    "platform": parsed.get("platform"),
                    "title": parsed.get("title"),
                    "kind": parsed.get("kind"),
                    "source": (parsed.get("video") or {}).get("source"),
                    "qualities": len((parsed.get("video") or {}).get("qualities") or []),
                    "images": len(parsed.get("images") or []),
                }
            )
        except ExtractError as exc:
            results.append(
                {
                    "input": link,
                    "status": "expected_error",
                    "code": exc.code,
                    "message": str(exc),
                }
            )
        except Exception as exc:
            results.append(
                {
                    "input": link,
                    "status": "unexpected_error",
                    "code": "unexpected",
                    "message": str(exc)[:500],
                }
            )
    output = {"count": len(results), "results": results}
    Path("live-matrix.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    for item in results:
        print(f"{item['status']:16} {item['input']} {item.get('title') or item.get('message', '')}")
    return 0 if all(item["status"] != "unexpected_error" for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
