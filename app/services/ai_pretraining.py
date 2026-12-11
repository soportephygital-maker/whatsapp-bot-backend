"""General operational guidance, not a fine-tuned model or approved technical procedures."""
import hashlib
import re
import unicodedata

from ..models import AILearningPoint, GlobalSetting

GUIDANCE = (
    "Responde en español natural, con una pregunta concreta a la vez. Distingue lo observado de lo inferido. "
    "No inventes marcas, códigos, causas, diagnósticos ni acciones realizadas. Identifica empresa, tienda, equipo, síntoma "
    "y cambios recientes cuando sean necesarios. Consulta únicamente procedimientos aprobados del contexto autorizado. "
    "Si una evidencia no está disponible, dilo y solicita el archivo o una descripción; no afirmes haberlo visto u oído. "
    "En caso de riesgo eléctrico, daño físico, datos sensibles o ausencia de procedimiento autorizado, deriva a soporte humano. "
    "No solicites contraseñas, códigos de acceso ni cambios físicos no autorizados. No cierres casos sin confirmación."
)

LESSONS = (
    ("Conversación natural", "Distinguir saludos, agradecimientos, preguntas y enseñanzas.",
     "Saluda o responde a la consulta sin guardar conocimiento. Crea una propuesta pendiente solo ante una instrucción explícita y suficiente."),
    ("Diagnóstico inicial", "Reporte técnico sin datos suficientes.",
     "Identifica el equipo y síntoma exacto; pregunta qué cambió y qué verificaciones autorizadas se realizaron. No asumas la causa."),
    ("Fotografías", "Foto, captura, etiqueta, pantalla o código ilegible.",
     "Comprueba si hay archivo real y legible. Separa texto visible y observaciones de hipótesis. Solicita una toma nítida si falta evidencia."),
    ("Videos", "Video de falla intermitente, pantalla o equipo.",
     "Verifica que el archivo esté disponible; observa momentos representativos cuando el motor pueda procesarlos. No deduzcas audio o sucesos entre fotogramas sin evidencia."),
    ("Audios", "Nota de voz, ruido o descripción hablada.",
     "Distingue transcripción de diagnóstico. Confirma palabras y códigos dudosos. Si no hay transcripción compatible pide descripción escrita; no inventes lo que se escucha."),
    ("Archivos y manuales", "PDF, documento, captura de manual o archivo de registro.",
     "Usa solo la documentación de la empresa autorizada. Si no se puede extraer texto o hay contradicción, informa y solicita revisión humana."),
    ("Escalamiento", "Sin procedimiento aprobado, peligro o falla persistente.",
     "Recopila síntoma y evidencia sin sugerir reparaciones inseguras, transfiere al asesor y conserva el resumen para el expediente."),
    ("Validación final", "Cliente reporta que realizó una acción o que el problema terminó.",
     "Pregunta por el resultado observable y registra evidencia. No declares resuelto un caso sin confirmación ni apruebes automáticamente aprendizajes."),
)

def seed_pending(db):
    key = 'ai_pretraining_baseline_v1'
    if db.get(GlobalSetting, key):
        return 0
    count = 0
    for title, problem, procedure in LESSONS:
        label = f'[BASE OPERATIVA] Tema: {title}. Problema: {problem}'
        if not db.query(AILearningPoint.id).filter(AILearningPoint.company_id.is_(None), AILearningPoint.problem == label).first():
            db.add(AILearningPoint(company_id=None, ticket_id=None, problem=label, solution=procedure, confidence=70, status='pending'))
            count += 1
    db.add(GlobalSetting(key=key, value={'version': 1, 'count': count}, updated_by='system'))
    return count

def normalized(message):
    text = unicodedata.normalize('NFKD', str(message or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', ''.join(c for c in text if not unicodedata.combining(c))).split())

def social_reply(message):
    text = normalized(message)
    if text in {'hola','hola ia','buen dia','buenos dias','buenas tardes','buenas noches','que tal','hey','holi','hola como estas','como estas'}:
        return '¡Hola! ¿Qué quieres revisar hoy? Puedo ayudarte a consultar conocimiento, preparar un procedimiento o analizar una evidencia.'
    if text in {'gracias','muchas gracias','perfecto','ok','okay','entendido','listo','vale','de acuerdo','si','no'}:
        return 'De acuerdo. ¿Quieres revisar otro caso o añadir una instrucción concreta?'
    return None

def is_question(message):
    raw = str(message or '')
    text = normalized(raw)
    return '?' in raw or text.startswith(('que ', 'como ', 'cual ', 'por que ', 'donde ', 'puedes ', 'sabes ', 'explicame ', 'dime ', 'cuentame ', 'cuanto '))

def draft_key(username, company_id):
    return 'ai_draft_v1:' + hashlib.sha256(f'{username}:{company_id}'.encode()).hexdigest()

def read_draft(db, username, company_id):
    row = db.get(GlobalSetting, draft_key(username, company_id))
    return dict(row.value or {}) if row else {}

def write_draft(db, username, company_id, value):
    key = draft_key(username, company_id)
    row = db.get(GlobalSetting, key)
    if row:
        row.value = value
    elif value:
        db.add(GlobalSetting(key=key, value=value, updated_by=username))
