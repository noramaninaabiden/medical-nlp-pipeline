import unittest
from unittest.mock import Mock, call, patch

import requests

from extract_note import post_with_retries


class OllamaRetryTests(unittest.TestCase):
    def successful_response(self):
        response = Mock()
        response.raise_for_status.return_value = None
        return response

    @patch("extract_note.time.sleep")
    @patch("extract_note.requests.post")
    def test_retries_connection_timeout_then_succeeds(self, post, sleep):
        response = self.successful_response()
        post.side_effect = [requests.Timeout("temporary timeout"), response]

        result = post_with_retries("http://ollama.test/api/chat", json_payload={})

        self.assertIs(result, response)
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(2)

    @patch("extract_note.time.sleep")
    @patch("extract_note.requests.post")
    def test_retries_server_error_then_succeeds(self, post, sleep):
        unavailable = Mock()
        unavailable.status_code = 503
        unavailable.raise_for_status.side_effect = requests.HTTPError(
            "service unavailable", response=unavailable
        )
        response = self.successful_response()
        post.side_effect = [unavailable, response]

        result = post_with_retries("http://ollama.test/api/chat", json_payload={})

        self.assertIs(result, response)
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(2)

    @patch("extract_note.time.sleep")
    @patch("extract_note.requests.post")
    def test_does_not_retry_client_error(self, post, sleep):
        bad_request = Mock()
        bad_request.status_code = 400
        bad_request.raise_for_status.side_effect = requests.HTTPError(
            "bad request", response=bad_request
        )
        post.return_value = bad_request

        with self.assertRaises(requests.HTTPError):
            post_with_retries("http://ollama.test/api/chat", json_payload={})

        post.assert_called_once()
        sleep.assert_not_called()

    @patch("extract_note.time.sleep")
    @patch("extract_note.requests.post")
    def test_stops_after_maximum_attempts(self, post, sleep):
        post.side_effect = requests.Timeout("Ollama unavailable")

        with self.assertRaises(requests.Timeout):
            post_with_retries("http://ollama.test/api/chat", json_payload={})

        self.assertEqual(post.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])


if __name__ == "__main__":
    unittest.main()
