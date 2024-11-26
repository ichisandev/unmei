import traceback
from typing import List

import fastapi

from services.llm import openai

router = fastapi.APIRouter()


def get_serializable_dict(json_obj):
    import json

    serializable_dict = {}
    for key, value in json_obj.items():
        try:
            json.dumps(value)
            serializable_dict[key] = value
        except Exception:
            pass
    return serializable_dict


@router.post("/openai")
def generate_analysis(args: openai.OpenAIRequest):
    try:
        output = openai.main(args)
    except Exception as e:
        traceback.print_exc()
        error = {type(e).__name__: str(e)}
        error.update(get_serializable_dict(e.__dict__))
        raise fastapi.HTTPException(status_code=error.get("status_code", 500), detail=error)
    return output
