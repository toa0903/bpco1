#!/usr/bin/env python3
"""index.html 안의 <script> 본문을 esprima로 파싱해 문법 오류를 잡는다 (브라우저 없이 빠르게)."""
import sys, re, esprima

path = sys.argv[1] if len(sys.argv) > 1 else "index.html"
html = open(path, encoding="utf-8").read()
blocks = []
for m in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S):
    blocks.append((html[:m.start()].count("\n") + 1, m.group(1)))

bad = 0
for line, src in blocks:
    try:
        esprima.parseScript(src)
        print("OK  inline script at html line %d (%d chars)" % (line, len(src)))
    except Exception as ex:
        bad += 1
        print("ERR inline script at html line %d: %s" % (line, ex))
        n = getattr(ex, "lineNumber", None)
        if n:
            lines = src.split("\n")
            for k in range(max(1, n - 2), min(len(lines), n + 2) + 1):
                print("   ", k, lines[k - 1][:180])
sys.exit(1 if bad else 0)
