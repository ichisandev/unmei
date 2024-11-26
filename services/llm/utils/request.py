import pandas as pd
import pydantic


class File(pydantic.BaseModel):
    filename: str
    content: str


class ChatInput(pydantic.BaseModel):
    prompt: str = None  # user prompts
    modified_response: str = None  # edited response
    history: list[dict] = []
    model: str = None
    max_tokens: int = None
    data: dict = None
    guardrails: bool = False
    files: list[File] = []
    response_format: dict = None
    tools: list[dict] = None
    word_limit: int = 500
    language: str = None
    system_content: str = "You are an ai assistant"

    @pydantic.model_validator(mode="after")
    def validate_payload(self):
        if self.modified_response and not self.history:
            raise ValueError("If modified response is given, history has to be given.")
        elif self.modified_response and self.history:
            self.history[-1]["content"] = self.modified_response
        if self.history and not self.prompt:
            raise ValueError("If history is given, prompt has to be given.")
        return self

    @pydantic.field_validator("prompt")
    @classmethod
    def empty_prompt(cls, v: str):
        if not v.strip():
            raise ValueError("prompt cannot be empty")
        # if len(v.split()) > 200:
        #     raise ValueError("prompt should be less than 200 words")
        return v


class ChatUsage(pydantic.BaseModel):
    model: str
    num_api_call: int
    latency: float  # total output latency
    input_tokens: int
    output_tokens: int
    input_price_usd: float
    output_price_usd: float


class Object(pydantic.BaseModel):
    category: str
    value: int | float
    period: int

    @pydantic.model_validator(mode="after")
    def turn_to_dict(self):
        return self.model_dump()


def json_to_df(json_data: list[dict], pivot=True):
    df = pd.DataFrame(json_data)
    if pivot:
        category = df.columns[df.dtypes == "object"]
        values = df.columns[(df.dtypes != "object") & (df.columns != "period")]
        is_int = df[values].dtypes.item() == "int64"
        df = df.pivot(index=category, columns="period", values=values)
        df = df.astype("Int64") if is_int else df
    return df


def df_to_str(df, return_format="csv"):
    if return_format == "csv":
        return df.to_csv(na_rep="NA")
    else:
        return df.to_string(na_rep="NA")
