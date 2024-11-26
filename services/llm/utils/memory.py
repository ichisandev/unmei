import tiktoken


def num_tokens_from_messages(messages, model):
    encoding = tiktoken.encoding_for_model(model)
    if model == "gpt-3.5-turbo-0301":
        tokens_per_message = 4  # every message follows <|start|>{role/name}\n{content}<|end|>\n
        tokens_per_name = -1  # if there's a name, the role is omitted
    else:
        tokens_per_message = 3
        tokens_per_name = 1

    num_tokens = 0
    for message in messages:
        num_tokens += tokens_per_message
        for key, value in message.items():
            num_tokens += len(encoding.encode(value))
            if key == "name":
                num_tokens += tokens_per_name
    num_tokens += 3  # every reply is primed with <|start|>assistant<|message|>

    return num_tokens


def truncate_messages(messages: list, model: str, error_msg: str, start_idx: int = 0):
    _, max_length, num_tokens = [int(s) for s in error_msg.split() if s.isdigit()]
    input_budget = max_length - 1000
    idx = start_idx
    while (num_tokens > input_budget) and (idx < len(messages) - 1):
        msg = messages[idx]
        next_msg = messages[idx + 1]
        if msg["role"] == "user" and next_msg["role"] == "assistant":
            messages = [msg for i, msg in enumerate(messages) if i not in [idx, idx + 1]]
        else:
            idx += 1
        num_tokens = num_tokens_from_messages(messages, model)

    return messages
