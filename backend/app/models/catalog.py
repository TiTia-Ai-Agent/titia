"""Known model providers. Most speak the OpenAI /chat/completions format, so one client covers them.

base_url and env names come from each provider's public docs and from the Hermes Agent provider reference.
Anything not listed here can be added as a "custom" OpenAI-compatible endpoint.
"""

PROVIDERS = [
    {"id": "openrouter", "name": "OpenRouter", "mode": "openai", "base_url": "https://openrouter.ai/api/v1",
     "env": "OPENROUTER_API_KEY", "needs_key": True, "free": True,
     "note": "One key, hundreds of models. Models whose id ends in :free cost nothing (daily request limits apply)."},
    {"id": "openai", "name": "OpenAI", "mode": "openai", "base_url": "https://api.openai.com/v1",
     "env": "OPENAI_API_KEY", "needs_key": True},
    {"id": "anthropic", "name": "Anthropic (Claude)", "mode": "anthropic", "base_url": "https://api.anthropic.com",
     "env": "ANTHROPIC_API_KEY", "needs_key": True},
    {"id": "gemini", "name": "Google Gemini", "mode": "openai",
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai", "env": "GEMINI_API_KEY",
     "needs_key": True, "free": True, "note": "Google AI Studio keys include a free tier."},
    {"id": "groq", "name": "Groq", "mode": "openai", "base_url": "https://api.groq.com/openai/v1",
     "env": "GROQ_API_KEY", "needs_key": True, "free": True, "note": "Fast inference. Has a free tier."},
    {"id": "cerebras", "name": "Cerebras", "mode": "openai", "base_url": "https://api.cerebras.ai/v1",
     "env": "CEREBRAS_API_KEY", "needs_key": True, "free": True},
    {"id": "nvidia", "name": "NVIDIA NIM", "mode": "openai", "base_url": "https://integrate.api.nvidia.com/v1",
     "env": "NVIDIA_API_KEY", "needs_key": True, "free": True, "note": "Free credits on sign-up (no card)."},
    {"id": "huggingface", "name": "Hugging Face", "mode": "openai", "base_url": "https://router.huggingface.co/v1",
     "env": "HF_TOKEN", "needs_key": True, "free": True,
     "note": "Monthly free credits. The token needs the Inference Providers permission."},
    {"id": "deepseek", "name": "DeepSeek", "mode": "openai", "base_url": "https://api.deepseek.com/v1",
     "env": "DEEPSEEK_API_KEY", "needs_key": True},
    {"id": "mistral", "name": "Mistral", "mode": "openai", "base_url": "https://api.mistral.ai/v1",
     "env": "MISTRAL_API_KEY", "needs_key": True},
    {"id": "together", "name": "Together AI", "mode": "openai", "base_url": "https://api.together.xyz/v1",
     "env": "TOGETHER_API_KEY", "needs_key": True},
    {"id": "fireworks", "name": "Fireworks AI", "mode": "openai", "base_url": "https://api.fireworks.ai/inference/v1",
     "env": "FIREWORKS_API_KEY", "needs_key": True},
    {"id": "xai", "name": "xAI (Grok)", "mode": "openai", "base_url": "https://api.x.ai/v1",
     "env": "XAI_API_KEY", "needs_key": True},
    {"id": "ollama", "name": "Ollama (on your computer)", "mode": "openai", "base_url": "http://localhost:11434/v1",
     "env": "", "needs_key": False, "local": True,
     "note": "Free and private. Needs a model with tool support and a context window of 16k or more."},
    {"id": "lmstudio", "name": "LM Studio (on your computer)", "mode": "openai", "base_url": "http://localhost:1234/v1",
     "env": "LM_API_KEY", "needs_key": False, "local": True},
    {"id": "vllm", "name": "vLLM server", "mode": "openai", "base_url": "http://localhost:8000/v1",
     "env": "", "needs_key": False, "local": True,
     "note": "Start vLLM with --enable-auto-tool-choice and a --tool-call-parser."},
    {"id": "llamacpp", "name": "llama.cpp server", "mode": "openai", "base_url": "http://localhost:8080/v1",
     "env": "", "needs_key": False, "local": True, "note": "Start llama-server with --jinja so tool calls work."},
    {"id": "custom", "name": "Custom OpenAI-compatible endpoint", "mode": "openai", "base_url": "",
     "env": "", "needs_key": False, "note": "Any server that implements /v1/chat/completions."},
]

BY_ID = {p["id"]: p for p in PROVIDERS}

# Starting points only. Always use "Fetch models" for the live list.
EXAMPLE_FREE = {
    "openrouter": ["nvidia/nemotron-3-super-120b-a12b:free", "z-ai/glm-5.2:free"],
}
