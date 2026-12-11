import unittest
from unittest.mock import MagicMock
from app.services.adaptive_support import guide

TREE={'nodos':{'menu':{'rutas':[{'palabras':['apagado'],'siguiente':'apagado_dano'}]},
    'apagado_dano':{'mensaje':'Revisa si hay daño visible.'},
    'pantalla_estado':{'opciones':[{'comando':'apagada','siguiente':'pantalla_reconexion'}]},
    'pantalla_reconexion':{'mensaje':'Revisión autorizada de pantalla.'},
    'sensores_tipo':{'opciones':[{'comando':'contenido cruzado','siguiente':'sensores_video'}]},
    'sensores_video':{'mensaje':'Envía un video corto del problema.'}}}

class AdaptiveSupportTests(unittest.TestCase):
    def run_guide(self, text, state='menu', current_state='otro_problema', action='no_match_first', tree=TREE):
        db=MagicMock()
        db.query.return_value.filter.return_value.order_by.return_value.limit.return_value.all.return_value=[]
        db.query.return_value.filter.return_value.order_by.return_value.offset.return_value.first.return_value=None
        return guide(db,tree=tree,company_id=1,conversation_id=1,state=state,current_state=current_state,text=text,action=action,existing_reply='')

    def test_coppel_paraphrase(self):
        result=self.run_guide('Mi etiqueta dejo de mostrar informacion')
        self.assertEqual(result.state,'apagado_dano')
        self.assertIn('Revisa si hay daño visible.',result.reply)

    def test_iqos_paraphrase(self):
        result=self.run_guide('El monitor no da imagen',state='pantalla_estado')
        self.assertEqual(result.state,'pantalla_reconexion')

    def test_video(self):
        result=self.run_guide('Sale otro video',state='sensores_tipo')
        self.assertEqual(result.state,'sensores_video')

    def test_no_action_override(self):
        self.assertIsNone(self.run_guide('Mi etiqueta sin imagen',action='ticket_close'))

    def test_identity_unchanged(self):
        self.assertIsNone(self.run_guide('Mi etiqueta sin imagen',state='__identity_required__'))

    def test_no_cross_tree(self):
        result=self.run_guide('Mi etiqueta sin imagen',tree={'nodos':{'menu':{'opciones':[]}}})
        self.assertEqual(result.source,'clarification')

    def test_safety(self):
        self.assertEqual(self.run_guide('Hay humo en la pantalla').source,'safety')

    def test_no_media_claim(self):
        self.assertIsNone(self.run_guide('[imagen recibida]'))

    def test_no_explicit_ticket_intercept(self):
        self.assertIsNone(self.run_guide('Quiero consultar mi ticket'))

    def test_uncertainty_does_not_advance(self):
        result=self.run_guide('No estoy seguro si quedo en negro')
        self.assertEqual(result.state,'menu')
        self.assertEqual(result.source,'clarification')

    def test_typo_example_similarity(self):
        from app.services.adaptive_support import _similarity
        self.assertGreater(_similarity('la pantalla quedo en negor','quedo en negro'),.7)

    def test_negation_changes_similarity(self):
        from app.services.adaptive_support import _similarity
        self.assertEqual(_similarity('no funciona','si funciona'),0)
