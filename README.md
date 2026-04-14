# unmei-chan 🎀

A Discord bot powered by Google's Gemini AI. Unmei-chan is a friendly virtual companion that can chat, read URLs, generate images, create polls, and detect objects in images.

## Features

- **AI Chat** — Conversational responses powered by Gemini, with per-channel message history
- **URL Reading** — Automatically reads and summarizes linked web pages using Gemini's URL Context tool
- **Image Understanding** — Analyzes images attached to messages
- **Object Detection** — Draws bounding boxes on images when asked (trigger: "tandain")
- **Image Generation** — Generates images from text prompts (triggers: "gambarkan", "gambarin")
- **Poll Creation** — Generates polls with emoji reactions from natural language (trigger: "poll")

## Project Structure

```
unmei-chan/
├── main.py                          # Entry point, Discord client setup
├── setup.py                         # Package dependencies
├── routers/
│   ├── main_router.py               # Top-level message router
│   └── message_router.py            # Routes messages to appropriate service
├── services/
│   ├── chatbot/
│   │   ├── chatbot.py               # Core chat logic and response handling
│   │   ├── gemini.py                # Gemini API client with retry logic
│   │   ├── memory.py                # Per-channel chat history storage
│   │   ├── regex.py                 # Bot name mention detection
│   │   └── content_fetcher.py       # Image download and base64 encoding
│   └── embed_component/
│       ├── generate_bounding_box.py  # Object detection with bounding boxes
│       ├── generate_image.py         # AI image generation
│       └── poll.py                   # Poll creation from natural language
└── utils/
    ├── config.py                     # Bot configuration and system prompt
    ├── intent.py                     # Discord intent setup
    └── logger.py                     # Logging configuration
```

## Setup

### Prerequisites

- Python 3.10+
- A [Discord bot token](https://discord.com/developers/docs/intro)
- A [Gemini API key](https://aistudio.google.com/apikey)

### Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/ichisandev/unmei-chan.git
   cd unmei-chan
   ```

2. Create a virtual environment and install dependencies:
   ```bash
   python -m venv venv
   source venv/bin/activate
   pip install .
   ```

3. Create a `.env` file in the root directory:
   ```env
   DISCORD_TOKEN=<your_discord_bot_token>
   GEMINI_API_KEY=<your_gemini_api_key>
   ```

### Docker

```bash
docker build -t unmei-chan .
docker run --env-file .env unmei-chan
```

## Configuration

Edit `utils/config.py` to customize the bot:

| Parameter | Description | Default |
|---|---|---|
| `BOT_NAME` | Bot's Discord username | `"unmei-chan"` |
| `NICKNAME_LIST` | Names that trigger the bot | `["unmei-chan", "mei-chan", "mei"]` |
| `GENAI_MODEL` | Gemini model for chat | `"gemini-2.0-flash-001"` |
| `MAX_MESSAGES` | Chat history length per channel | `30` |
| `ADMIN_IDS` | Discord user IDs with admin access | — |

## Usage

### Running Locally

```bash
source venv/bin/activate
python main.py
```

### Running with PM2

```bash
pm2 start main.py --name unmei --interpreter python
```

### Interacting with the Bot

- **Chat**: Mention the bot by name (e.g., "mei-chan what's up?")
- **Send a URL**: Include a link in your message and mention the bot — it will read and respond based on the page content
- **Send an image**: Attach an image and mention the bot for analysis
- **Object detection**: Attach an image and say "tandain" to get bounding boxes
- **Generate an image**: Say "gambarkan" or "gambarin" followed by a description
- **Create a poll**: Include "poll" in your message with a topic

## Contributing

Contributions are welcome! Feel free to submit issues or pull requests.
