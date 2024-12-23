# Discord Bot Repository

Welcome to the Discord Bot Repository! This project helps you create your own Discord bot integrated with generative AI. Whether you want to manage your server, entertain your friends, or experiment with generative AI, this bot can be customized to suit your needs.

## Getting Started

Before diving into the repository, familiarize yourself with Discord bot concepts and setup using these resources:

- [Discord Developer Documentation](https://discord.com/developers/docs/intro)
- [Guide to Building a Discord Bot in Python](https://www.geeksforgeeks.org/discord-bot-in-python/)

## Installation

### Docker Installation

To build and run the bot using Docker:

1. Build the Docker image:
   ```bash
   docker build -t <image_name> .
   ```

2. Run the Docker container (make sure to mount your .env file and adjust paths if needed):
   ```bash
   docker run --env-file .env <image_name>
   ```

### Local Installation

1. Create a virtual environment:
   ```bash
   py -m venv venv
   venv/scripts/activate
   ```
2. Install dependencies:
   ```bash
   pip install .
   ```

## Setup
To use the bot, follow these steps:

1. Create a .env file in the root directory with the following contents:
   ```env
   DISCORD_TOKEN=<your_discord_bot_token>
   GEMINI_API_KEY=<your_gemini_api_key>
   ```

2. Modify utils/config.py to match your requirements. Below are the configurable parameters:
   ```python
   BOT_NAME = "unmei-chan"  # Bot name in Discord
    NICKNAME_LIST = ["unmei-chan", "mei-chan"]  # Names to call the bot
    GENAI_MODEL = "gemini-1.5-flash"  # Generative AI model to use
    MAX_MESSAGES = 10  # Number of message history to feed into the generative AI
    SYSTEM_INSTRUCTION = "Assist users with friendly and helpful responses."  # Instruction for the generative AI
   ```

## Running the Bot
Once setup is complete, start the bot:

* Docker: Use the docker run command as described above.
* Locally: Activate your virtual environment and run the bot script:
  ```bash
  py main.py
  ```

## Contributing
Contributions are welcome! Feel free to submit issues or pull requests to improve the bot.