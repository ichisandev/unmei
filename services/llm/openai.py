from .utils import genai, request
from .routing import module_routing


class OpenAIRequest(request.ChatInput):
    image_urls: list[str] = None
    input_guardrails: str = None
    output_guardrails: str = None


def main(args: OpenAIRequest):
    args = module_routing(args)
    bot = genai.model_routing(args)
    if args.input_guardrails or args.output_guardrails:
        response = genai.respond_with_guardrails(
            bot, args, ig_system=args.input_guardrails, og_system=args.output_guardrails
        )
    else:
        response = genai.process_prompts(bot, args)

    output = {
        "history": bot.messages,
        "response": response,
        "word_count": len(response.split()) if isinstance(response, str) else None,
        "usage": genai.get_output_usage(bot),
    }
    return output
