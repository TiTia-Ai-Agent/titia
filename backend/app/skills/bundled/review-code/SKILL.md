---
name: review-code
description: Review a change or a file for bugs, security problems and unclear code. Use when the person asks for a review or a second opinion on code.
---
# Review code

1. Read what the code is meant to do. Then read the code, in the order it runs.
2. Look for, in this order: wrong results; crashes on empty or odd input; security (user input reaching a shell, a query, a path or a page; secrets in code); missing error handling; then readability.
3. For each finding give: file and line, what goes wrong, a concrete input that triggers it, and a fix. Skip style opinions unless they hide a bug.
4. Run the tests if there are any (`terminal`). Say if there are none.
5. End with a verdict: safe to use, fix first, or needs a rethink. List what you did not check.
