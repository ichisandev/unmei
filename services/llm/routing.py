def vision_prompt(args):
    modified_prompt = [{"type": "text", "text": args.prompt}]
    modified_prompt.extend([{"type": "image_url", "image_url": {"url": url}} for url in args.image_urls])
    return modified_prompt


def module_routing(args):
    if args.image_urls:
        args.prompt = vision_prompt(args)
    return args
