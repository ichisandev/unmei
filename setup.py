from setuptools import find_packages, setup

install_requires = [
    "discord.py>=2.3,<3",
    "httpx>=0.27,<1",
    "python-dotenv>=1,<2",
    "pillow",
    "ddgs>=9,<10",
    "trafilatura>=1.6",
    "youtube-transcript-api>=0.6",
    "yt-dlp",
    "pypdf>=4",
]

extras_require = {
    "dev": ["pytest", "pytest-cov"],
    # Headless-browser fallback for JS-only pages; also run: playwright install chromium
    "browser": ["playwright>=1.40"],
}

if __name__ == "__main__":
    setup(
        name="unmei-chan",
        version="2.0",
        description="Discord companion bot with persistent memory",
        author="Muhammad Nur Ichsan",
        packages=find_packages(),
        install_requires=install_requires,
        extras_require=extras_require,
    )
