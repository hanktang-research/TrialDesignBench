"""The five evaluated models: serving endpoint and output-token cap (paper Appendix G).

No temperature or other decoding parameter is sent, so each endpoint runs at its own default, the same for every
configuration and run. JSON output mode is not used because not every endpoint accepts it. GPT-5 and o3 get a
larger cap under the tree prompt because their reasoning tokens count against it."""
MODELS = {
    'claude-opus-5': {'endpoint': 'databricks-claude-opus-5', 'max_tokens': {'direct': 8192, 'tree': 8192}},
    'gpt-5': {'endpoint': 'openai-gpt-5', 'max_tokens': {'direct': 6144, 'tree': 10240}},
    'o3': {'endpoint': 'openai-gpt-o3', 'max_tokens': {'direct': 6144, 'tree': 10240}},
    'gpt-oss-120b': {'endpoint': 'databricks-gpt-oss-120b', 'max_tokens': {'direct': 8192, 'tree': 8192}},
    'llama-4-maverick': {'endpoint': 'databricks-llama-4-maverick', 'max_tokens': {'direct': 8192, 'tree': 8192}},
}
CONFIGS = ['A', 'B', 'C', 'D', 'E']
TREE_CONFIGS = ('D', 'E')


def max_tokens_for(model, config):
    return MODELS[model]['max_tokens']['tree' if config in TREE_CONFIGS else 'direct']
