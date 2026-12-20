---
name: debug-a-problem
description: Find why something is broken (code, a command, a website, a setup) by testing one idea at a time. Use when the person says it fails, errors or does not work.
---
# Debug a problem

1. Get the exact error text and what the person did just before it. If missing, ask for it once.
2. Reproduce it yourself with `terminal` or `execute_code` when it is safe to. Do not guess from the message alone.
3. Write 2 or 3 likely causes, most likely first. Test one at a time and change one thing per test.
4. Read the code or the log around the failure with `read_file` and `search_files` before editing.
5. Fix the cause, not the symptom. Run the failing case again to prove it is fixed.
6. Report: what was wrong, what you changed, how you checked it. Mention anything you could not test.
7. Never run commands that delete or overwrite data to "see what happens". Use a copy.
