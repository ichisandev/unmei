import unittest
from unittest.mock import patch, MagicMock
from google.api_core import exceptions
from services.chatbot.gemini import generate_content_with_retry

class TestGeminiRetry(unittest.TestCase):
    @patch('services.chatbot.gemini.model.generate_content')
    def test_retry_success_after_failure(self, mock_generate):
        # Simulasi: Gagal sekali (429), lalu berhasil
        mock_generate.side_effect = [
            exceptions.ResourceExhausted("Rate limit"),
            MagicMock(text="Success!")
        ]
        
        result = generate_content_with_retry("Hello")
        self.assertEqual(result.text, "Success!")
        self.assertEqual(mock_generate.call_count, 2)

    @patch('services.chatbot.gemini.model.generate_content')
    def test_max_retries_reached(self, mock_generate):
        # Simulasi: Gagal terus sampai max retries
        mock_generate.side_effect = exceptions.ResourceExhausted("Rate limit")
        
        result = generate_content_with_retry("Hello")
        self.assertIsNone(result)
        self.assertEqual(mock_generate.call_count, 3)

if __name__ == '__main__':
    unittest.main()
