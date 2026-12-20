---
name: learn-from-documents
description: Answer from the person's own documents in the knowledge base and say which document the answer came from. Use for questions about their policies, notes, manuals or files.
---
# Answer from the knowledge base

1. Call `knowledge_search` with the key words of the question. Try a second search with other words if the first finds nothing.
2. Answer only from what came back. Name the document for each fact.
3. If the documents do not answer it, say "not in your documents" and offer to search the web instead. Do not fill in from memory.
4. If two documents disagree, show both and point out the dates.
5. Use `knowledge_list` when the person asks what is in the knowledge base.
