import io
import unittest
from unittest.mock import MagicMock, patch
from PIL import Image

from app.services import ai_learning, ai_pretraining, ai_media_inspection


class TestBaseline(unittest.TestCase):
    def test_greeting_does_not_create_learning(self):
        db = MagicMock()
        with patch.object(ai_pretraining, 'write_draft') as clear, patch.object(ai_learning, '_interpret_admin_training') as learn:
            result = ai_learning.admin_chat(db, username='admin', message='hola', company_id=1)
        self.assertEqual(result['training_state'], 'conversation')
        self.assertIn('Hola', result['reply'])
        learn.assert_not_called()
        clear.assert_called_once_with(db, 'admin', 1, {})

    def test_question_does_not_reuse_training(self):
        db = MagicMock()
        with patch.object(ai_pretraining, 'read_draft', return_value={'problem':'A','procedure':'B'}), patch.object(ai_pretraining, 'write_draft'):
            self.assertIsNone(ai_learning._interpret_admin_training(db, username='admin', message='¿Cómo estás?', company_id=1))

    def test_draft_is_company_scoped(self):
        self.assertNotEqual(ai_pretraining.draft_key('admin', 1), ai_pretraining.draft_key('admin', 2))

    def test_image_local_without_network(self):
        stream = io.BytesIO()
        Image.new('RGB', (100, 50)).save(stream, 'PNG')
        with patch.object(ai_media_inspection.requests, 'post') as send:
            result = ai_media_inspection.inspect_media(stream.getvalue(), 'test.png', provider='openai')
        self.assertEqual(result['kind'], 'imagen')
        self.assertEqual(result['format'], 'PNG')
        self.assertFalse(result['semantic_analyzed'])
        send.assert_not_called()

    def test_pdf_is_identified_not_interpreted(self):
        result = ai_media_inspection.inspect_media(b'%PDF-1.4\n', 'test.pdf')
        self.assertEqual(result['kind'], 'documento')
        self.assertFalse(result['semantic_analyzed'])

    def test_empty_file(self):
        with self.assertRaises(ValueError):
            ai_media_inspection.inspect_media(b'', 'empty')
