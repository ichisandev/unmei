from typing import Literal

import pydantic

from . import gpt, memory, request


def add_word_limit_prompt(prompts: list[str], word_limit: int):
    num_words = word_limit // len(prompts) if prompts else word_limit
    suffix = f"Your response should be no more than {num_words} words."
    return [prompt + suffix for prompt in prompts]


def add_language_prompt(prompts: list[str], language: str):
    suffix = f"Please use {language} language."
    return [prompt + suffix for prompt in prompts]


def model_routing(chat_input: request.ChatInput):
    provider_class = gpt.GPT
    return provider_class(
        max_tokens=chat_input.max_tokens,
        messages=chat_input.history,
        model=chat_input.model,
        system=chat_input.system_content,
        response_format=chat_input.response_format,
        tools_and_functions=chat_input.tools,
    )


def process_prompts(bot, args: request.ChatInput):
    prompts = []
    if args.prompt:
        prompts = [args.prompt]
        prompts = add_word_limit_prompt(prompts, args.word_limit) if args.word_limit != 500 else prompts
    elif args.data:
        prompts = args.data.get_prompts()
        prompts = add_word_limit_prompt(prompts, args.word_limit)
    prompts = add_language_prompt(prompts, args.language) if args.language else prompts
    try:
        response = bot(prompts)
    except Exception as e:
        if hasattr(e, "code") and e.code == "context_length_exceeded":
            bot.messages = memory.truncate_messages(bot.messages, bot.model, e.message, start_idx=1)
        else:
            raise e
        response = bot(prompts)
    return response


class Rails(pydantic.BaseModel):
    answer: Literal["allowed", "not_allowed"]


def input_guardrails(bot: gpt.GPT, prompt: str, system: str):
    output = bot.extract_json(response_model=Rails, prompt=prompt, system=system)
    return output.answer


def output_guardrails(bot: gpt.GPT, response: str, system: str):
    output = bot.extract_json(response_model=Rails, prompt=response, system=system)
    if output.answer == "not_allowed":
        bot.messages = bot.messages[:-2]
    return output.answer


def respond_with_guardrails(bot: gpt.GPT, args: request.ChatInput, ig_system=None, og_system=None):
    error_msg = f"""Sorry, I am unable to respond to '{args.prompt}' as I can only respond to HR related tasks.
    You can try a different prompt in case I misunderstood you."""

    # input guardrails
    if ig_system and input_guardrails(bot, args.prompt, ig_system) == "not_allowed":
        return error_msg

    msg = process_prompts(bot, args)

    # output guardrails
    if og_system and output_guardrails(bot, msg, og_system) == "not_allowed":
        return error_msg

    return msg


def get_output_usage(bot):
    return request.ChatUsage(
        model=bot.model,
        num_api_call=len(bot.responses),
        latency=sum(response.usage.latency for response in bot.responses),
        input_tokens=sum(
            resp.usage.prompt_tokens if hasattr(resp.usage, "prompt_tokens") else resp.usage.input_tokens
            for resp in bot.responses
        ),
        output_tokens=sum(
            resp.usage.completion_tokens if hasattr(resp.usage, "completion_tokens") else resp.usage.output_tokens
            for resp in bot.responses
        ),
        input_price_usd=round(sum(response.usage.input_price for response in bot.responses), 5),
        output_price_usd=round(sum(response.usage.output_price for response in bot.responses), 5),
    )
