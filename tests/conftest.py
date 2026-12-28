import os

# A developer's .env may point at paid APIs or real sites. Tests never should.
os.environ["AGENTFLOW_LLM"] = "scripted"
os.environ["AGENTFLOW_EMBEDDINGS"] = "words"
os.environ["AGENTFLOW_HTTP_ALLOWED_HOSTS"] = "[]"
