"""Provider-abstracted LLM client — the single module allowed to call LLM APIs.

Per architecture §16 ("Shadow-AI containment"), only the NLU and NLG services
may use this, and they receive it by injection.
"""
