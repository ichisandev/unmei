# utils package for projects in services
# services package for testing
from setuptools import find_packages, setup

install_requires = [
    "fastapi>=0.104.1, <1",
    "apscheduler",
    "uvicorn[standard]>=0.24.0",
    "discord",
    "pandas>=2, <3",
    # "SQLAlchemy>=2.0.23, <3",
    ## gen ai
    "openai>=1, <2",
    "google-generativeai",
    "anthropic>=0, <1",
    "tiktoken>=0, <1",  # memory, retrieval
    ## file reader (resume parser)
    "python-multipart>=0, <1",  # file upload
    "instructor>=1, <2",  # also output guardrails
    "nltk>=3, <4",  # nltk for text similarity
    "babel>=2, <3",
    "httpx==0.27.2",
]

extras_require = {
    "dev": [
        # "mlflow",
        # "black>=18.6b4,<21",
        "pytest",
        "pytest-cov",
        "httpx",
        # "pytest-mock>=3.6.1",  # for access to mock fixtures in pytest
    ],
}

if __name__ == "__main__":
    setup(
        name="unmei-chan",
        version="0.1",
        description="webhook for discord bot unmei-chan",
        author="Muhammad Nur Ichsan",
        packages=find_packages(),
        install_requires=install_requires,
        extras_require=extras_require,
    )
