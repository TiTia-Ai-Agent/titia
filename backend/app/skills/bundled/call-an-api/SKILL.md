---
name: call-an-api
description: Call a web service with the person's stored secret without ever seeing the secret. Use for GitHub, payment, CRM, email-service and other API requests.
---
# Call an API

1. Find the secret's name in the vault list the person gave you. Never ask them to paste a key into chat and never print one.
2. Use `http_request` with the secret by name. It is only sent to the host that secret is bound to.
3. Start with a GET to read. A POST, PUT or DELETE changes something, so say what it will do and wait for the person's yes.
4. Read the status code. 401 or 403 means the secret is wrong or lacks rights; 404 the address is wrong; 429 wait and retry once.
5. Report what came back in plain words. Do not dump the raw response unless asked.
