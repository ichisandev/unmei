import json
import os
import time

import instructor
import openai
from dotenv import load_dotenv

PRICING = {
    # chat
    "gpt-4o-2024-08-06": {"input": 0.025 / 1000, "output": 0.010 / 1000},
    "gpt-4o-mini-2024-07-18": {"input": 0.00015 / 1000, "output": 0.0006 / 1000},
    "gpt-4o-2024-05-13": {"input": 0.005 / 1000, "output": 0.015 / 1000},
    "gpt-4-0125-preview": {"input": 0.01 / 1000, "output": 0.03 / 1000},
    "gpt-4-1106-preview": {"input": 0.01 / 1000, "output": 0.03 / 1000},
    "gpt-4-1106-vision-preview": {"input": 0.01 / 1000, "output": 0.03 / 1000},
    "gpt-4-0613": {"input": 0.03 / 1000, "output": 0.06 / 1000},
    "gpt-4-32k-0613": {"input": 0.06 / 1000, "output": 0.12 / 1000},
    "gpt-3.5-turbo-0125": {"input": 0.0005 / 1000, "output": 0.0015 / 1000},
    "gpt-3.5-turbo-1106": {"input": 0.001 / 1000, "output": 0.002 / 1000},
    # embedding
    "text-embedding-ada-002-v2": 0.0001 / 1000,
    # deprecated
    # "gpt-4-0314": {"input": 0.03 / 1000, "output": 0.06 / 1000},  # legacy 13-06-24
    # "gpt-4-32k-0314": {"input": 0.06 / 1000, "output": 0.12 / 1000},  # legacy 13-06-24
    # "gpt-3.5-turbo-0613": {"input": 0.0015 / 1000, "output": 0.002 / 1000},  # legacy 13-06-24
    # "gpt-3.5-turbo-16k-0613": {"input": 0.003 / 1000, "output": 0.004 / 1000},  # legacy 13-06-24
    # "gpt-3.5-turbo-0301": {"input": 0.0015 / 1000, "output": 0.002 / 1000},  # legacy 13-06-24
}


class GPT:
    def __init__(
        self,
        system="",
        messages=None,
        model=None,
        temperature=0,
        max_tokens=None,
        tools_and_functions=None,
        json_mode=False,
        response_format=None,
    ):
        load_dotenv()
        self.client = openai.OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))
        self.system = [{"role": "system", "content": system}] if system else []
        self.messages = [] if not messages else messages
        self.model = model if model else "gpt-4o-mini-2024-07-18"
        self.responses = []
        self.json_mode = json_mode

        # set additional model arguments
        self.params = {"temperature": temperature, "max_tokens": max_tokens, "response_format": response_format}
        if tools_and_functions:
            tools, self.functions = tools_and_functions
            self.params.update({"tools": tools})
        if self.json_mode:
            self.params.update({"response_format": {"type": "json_object"}})

    def __call__(self, prompts: list[str], return_tool_outputs=False):
        responses = []
        for prompt in prompts:
            self.messages.append({"role": "user", "content": prompt})
            response = self.get_completions()
            responses.append(response)
            tool_calls = response.choices[0].message.tool_calls
            if tool_calls:
                self.call_function(tool_calls)  # append function output
                if not return_tool_outputs:
                    response = self.get_completions(exclude_tools=True)
        if return_tool_outputs:
            output = [{**msg, "content": json.loads(msg["content"])} for msg in self.messages if msg["role"] == "tool"]
            return output
        else:
            response_texts = [response.choices[0].message.content for response in responses]
            if self.json_mode or self.params["response_format"]:
                output = [json.loads(text) for text in response_texts]
            else:
                output = "\n\n".join(response_texts)
            return output

    def get_completions(self, exclude_tools=False):
        params = {k: v for k, v in self.params.items() if k != "tools"} if exclude_tools else self.params
        start_time = time.time()
        response = self.client.chat.completions.create(
            model=self.model,
            messages=self.system + self.messages,
            **params,
        )
        response.usage.latency = round(time.time() - start_time, 3)
        response.usage.input_price = PRICING[response.model]["input"] * response.usage.prompt_tokens
        response.usage.output_price = PRICING[response.model]["output"] * response.usage.completion_tokens
        if not params["response_format"]:
            response.choices[0].message.content = (
                response.choices[0].message.content.replace("*", "").replace("&gt;", ">").replace("&lt;", "<")
            )
        self.responses.append(response)
        self.messages.append(response.choices[0].message.model_dump(exclude_none=True))
        return response

    def get_embeddings(self, input_text):
        start_time = time.time()
        response = self.client.embeddings.create(
            model="text-embedding-ada-002",
            input=input_text,
        )
        response.usage.latency = round(time.time() - start_time, 3)
        response.usage.input_price = PRICING[response.model] * response.usage.prompt_tokens
        response.usage.completion_tokens = response.usage.output_price = 0
        self.responses.append(response)
        return response

    def call_function(self, tool_calls):
        for tool_call in tool_calls:
            function_name = tool_call.function.name
            function_to_call = self.functions[function_name]
            function_args = json.loads(tool_call.function.arguments)
            function_response = function_to_call(function_args)
            self.messages.append(
                {
                    "tool_call_id": tool_call.id,
                    "role": "tool",  # to see function arguments in messages
                    "name": function_name,
                    "content": json.dumps(function_response),
                }
            )

    def extract_json(self, response_model, prompt, history=None, system=None):
        start_time = time.time()
        instructor_client = instructor.patch(self.client)
        messages = [{"role": "user", "content": prompt}]
        if history:
            messages = history + messages
        if system:
            messages.insert(0, {"role": "system", "content": system})
        resp_model = instructor_client.chat.completions.create(
            model=self.model,
            response_model=response_model,
            max_retries=2,
            temperature=0,
            messages=messages,
        )
        response = resp_model._raw_response
        response.usage.latency = round(time.time() - start_time, 3)
        response.usage.input_price = PRICING[response.model]["input"] * response.usage.prompt_tokens
        response.usage.output_price = PRICING[response.model]["output"] * response.usage.completion_tokens
        self.responses.append(response)
        self.messages.extend(messages)
        self.messages.append(
            {
                "role": "system",
                "content": "".join("{}{}".format(key, val) for key, val in resp_model.model_dump().items()),
            },
        )
        return resp_model
