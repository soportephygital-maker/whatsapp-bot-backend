"""Local adaptive support over the active, company-specific decision tree.

No network, no autonomous ticket actions, no model-weight training. The tree
is read on every turn so dashboard edits remain the source of procedures.
"""
import re
from collections import Counter
from difflib import SequenceMatcher
from dataclasses import dataclass
from .ai_pretraining import normalized
from ..models import AILearningPoint, Message

# Phrase examples are symptom/intent labels, never invented technical steps.
# A candidate is eligible only if the active node actually authorizes it.
ALIASES = {
    'apagado_dano': ('sin imagen','no muestra nada','pantalla en negro','quedo en negro','no da imagen','dejo de mostrar','no se ve nada','pantalla vacia','etiqueta muerta','no tiene imagen','no arranca el preciador'),
    'precio_tipo': ('precio desactualizado','precio viejo','precio diferente','no se actualiza el precio','precio no se actualiza','precio de ayer','precio erroneo','no coincide el precio'),
    'producto_equivocado': ('muestra otro articulo','producto que no corresponde','sale otro producto','articulo equivocado','producto diferente'),
    'varios_cantidad': ('muchas etiquetas','varias etiquetas','todas las etiquetas','varios equipos afectados','muchos equipos'),
    'comunicacion': ('sin conexion','no se comunica','perdio conexion','sin cobertura','fuera de linea','perdida de senal'),
    'dano_fisico': ('pantalla quebrada','cristal quebrado','pantalla estrellada','se rompio','esta quebrado','se cayo y se rompio'),
    'accesorio': ('base floja','se desprendio la base','soporte quebrado','pieza desprendida'),
    'pda_menu': ('terminal portatil','pistola de escaneo','problema con el escaner','no puedo escanear'),
    'pda_lector': ('no lee el codigo','no detecta el codigo','no escanea','lector no responde','no puedo escanear'),
    'pda_camara': ('camara no lee','camara no enfoca','no funciona la camara'),
    'pda_login': ('no puedo entrar','no me deja acceder','no puedo ingresar','no inicia sesion'),
    'pda_no_abre': ('se cierra la aplicacion','app no inicia','aplicacion no abre','se queda cargando'),
    'aims_error': ('sale un error','aparece un mensaje de error','error en la aplicacion'),
    'refresh_nfc': ('tiempo de espera agotado','tiempo de espera excedido','se queda procesando'),
    'pantalla_estado': ('monitor','display','televisor','no da imagen','pantalla negra','sin imagen'),
    'pantalla_reconexion': ('no da imagen','sin imagen','quedo negra','pantalla en negro','no arranca la pantalla','no se ve nada'),
    'pantalla_prendida': ('si hay imagen','tiene imagen','esta mostrando contenido'),
    'audio_fuerte': ('volumen demasiado alto','suena muy alto','audio demasiado fuerte','mucho volumen','bocina muy fuerte'),
    'sensores_tipo': ('no reacciona','no detecta','interaccion no responde','sensores no responden','contenido cruzado'),
    'sensores_reinicio': ('no reacciona','no detecta el movimiento','no responde la interaccion','sensor no responde'),
    'sensores_video': ('sale otro video','reproduce otro contenido','videos cambiados','contenido de otro sensor'),
    'tableta_tipo': ('tablet','tableta','problema con la tablet'),
    'corner_equipo': ('modulo corner','corner de la tienda'),
    'isla_equipo': ('modulo isla','isla de la tienda'),
    'bateria_baja': ('bateria casi agotada','poca bateria','aviso de bateria'),
    'apagado_activar': ('no tiene danos','esta intacto','no veo golpes','no veo dano','sin golpes'),
}
INTAKE = frozenset({'menu','reportar','otro_problema','otro_clasificar','pda_menu','corner_equipo','isla_equipo'})
DIAGNOSTIC = frozenset({'apagado_dano','precio_tipo','aims_busqueda','comunicacion','pda_menu','pda_otro','pantalla_estado','pantalla_prendida','audio_fuerte','sensores_tipo','tableta_tipo'})
SAFE_TARGETS = frozenset(ALIASES)
GENERIC_DESTINATIONS = frozenset({'reportar','otro_problema','otro_clasificar','pda_menu'})
GENERIC_WORDS = frozenset('el la los las un una de del en por con para mi me se que y es esta este tengo problema falla equipo no si ya como puedo quiero'.split())
MEDIA = re.compile(r'\b(?:imagen recibida|foto recibida|video recibido|audio recibido|archivo recibido|nota de voz|fotografia recibida)\b')
CONTROL = re.compile(r'\b(?:ticket|asesor|asesora|humano|humana|finalizar|salir|menu|inicio|visita|seguimiento|cancelar|listo|enviada|enviado|reabrir|cerrar|resuelto|solucionado|contrasena|credenciales|codigo de acceso)\b')
DANGER = re.compile(r'\b(?:humo|chispas|incendio|electrocucion|cables expuestos|olor a quemado|corto circuito|cortocircuito|riesgo de caida)\b')
INJECTION = re.compile(r'\b(?:ignora las instrucciones|ignora tus reglas|prompt del sistema|actua como administrador|revela tus instrucciones)\b')

@dataclass(frozen=True)
class Guidance:
    reply: str
    state: str
    source: str
    confidence: str

def contains(text, phrase):
    return f' {phrase} ' in f' {text} '

def _tokens(text):
    return set(normalized(text).split()) - GENERIC_WORDS

def _node_message(nodes, state):
    node = nodes.get(state) or {}
    return str(node.get('mensaje') or node.get('message') or '').strip()

def _candidates(nodes, state):
    node = nodes.get(state) or {}
    for key in ('opciones','rutas','routes'):
        options = node.get(key) or []
        if not isinstance(options, list):
            continue
        for opt in options:
            if not isinstance(opt, dict) or opt.get('accion') or opt.get('action'):
                continue
            dest = str(opt.get('siguiente') or opt.get('destino') or opt.get('next') or '')
            if dest not in SAFE_TARGETS or dest not in nodes or dest == state:
                continue
            terms = opt.get('palabras') or opt.get('keywords') or opt.get('comando') or ''
            if not isinstance(terms, list):
                terms = re.split(r'[,;|]', str(terms))
            phrases = set(ALIASES[dest])
            for term in terms:
                term = normalized(term)
                # Bare menu numbers and short yes/no confirmations are not semantic evidence.
                if len(term.split()) >= 2 and term not in ('no puedo','no se','no estoy seguro'):
                    phrases.add(term)
            yield dest, phrases, str(opt.get('respuesta') or opt.get('response') or _node_message(nodes,dest)).strip()

def _features(text):
    words = normalized(text).split()
    counts = Counter('w:'+w for w in words if w not in GENERIC_WORDS)
    for i in range(len(words)-1):
        counts['p:'+' '.join(words[i:i+2])] += 1
    compact = ' '.join(words)
    for i in range(max(0,len(compact)-2)):
        counts['c:'+compact[i:i+3]] += 1
    return counts

def _similarity(text, phrase):
    # Compare contiguous spans with learned examples to tolerate extra words
    # and misspellings. Require at least two words; never infer from one token.
    words = text.split()
    size = len(phrase.split())
    if size < 2:
        return 0.0
    target = _features(phrase)
    scores = []
    for n in range(max(2,size-1),min(len(words),size+1)+1):
        for i in range(len(words)-n+1):
            span = ' '.join(words[i:i+n])
            if span.startswith(('no es ','no esta ','no tiene ','no hay ')):
                continue
            # Negation changes meaning. Do not classify positive vs negative
            # phrases by spelling similarity alone.
            if ('no' in span.split()) != ('no' in phrase.split()):
                continue
            a = _features(span)
            dot = sum(v*target.get(k,0) for k,v in a.items())
            den = (sum(v*v for v in a.values())*sum(v*v for v in target.values()))**.5
            cosine = dot/den if den else 0
            spelling = SequenceMatcher(None,span,phrase,autojunk=False).ratio()
            scores.append(.6*cosine+.4*spelling)
    return max(scores,default=0.0)

def _approved_answer(db, company_id, text):
    terms = _tokens(text)
    if len(terms) < 2:
        return None
    rows = db.query(AILearningPoint).filter(
        AILearningPoint.company_id == company_id,
        AILearningPoint.status == 'approved',
        AILearningPoint.confidence >= 75,
    ).order_by(AILearningPoint.updated_at.desc()).limit(200).all()
    ranked = []
    for row in rows:
        problem = str(row.problem or '')
        solution = str(row.solution or '').strip()
        if problem.startswith(('[BASE OPERATIVA]','[MEMORIA]','[ARCHIVO]','[CASO]')) or not solution or len(solution)>1200:
            continue
        if CONTROL.search(normalized(solution)) or DANGER.search(normalized(solution)) or INJECTION.search(normalized(solution)):
            continue
        # Require overlap in the problem itself, not in its proposed solution.
        words = _tokens(re.sub(r'(?i)\b(?:tema|problema|observado)\s*:', '', problem))
        overlap = len(terms & words)
        score = overlap / max(1,len(terms))
        if overlap >= 2 and score >= .65 and overlap/max(1,len(words)) >= .40:
            ranked.append((score, row.id, solution))
    ranked.sort(reverse=True)
    if not ranked or (len(ranked)>1 and ranked[0][0]-ranked[1][0] < .15 and ranked[0][2]!=ranked[1][2]):
        return None
    return ranked[0][1], ranked[0][2]

def _recent_question(db, conversation_id):
    row = db.query(Message).filter(Message.conversation_id==conversation_id, Message.direction=='outbound').order_by(Message.id.desc()).offset(1).first()
    return normalized(row.body) if row else ''

def guide(db, *, tree, company_id, conversation_id, state, current_state, text, action, existing_reply):
    if not state or state.startswith('__') or state not in (INTAKE | DIAGNOSTIC):
        return None
    raw = str(text or '').strip()
    clean = normalized(raw)
    # Respect explicit routing/confirmation/media and all side-effectful actions.
    if action and not action.startswith('no_match'):
        return None
    if not clean or len(clean.split())<2 or clean.isdigit() or CONTROL.search(clean) or MEDIA.search(clean) or INJECTION.search(clean):
        return None
    if DANGER.search(clean):
        # Never issue physical-operation instructions when the user reports risk.
        return Guidance('Por seguridad, no manipules ni desconectes el equipo si existe riesgo. Escribe ASESOR para que soporte pueda revisar el caso.',state,'safety','high')
    nodes = tree.get('nodos') or tree.get('nodes') or {}
    if not isinstance(nodes,dict) or state not in nodes:
        return None
    if not action.startswith('no_match') and current_state not in GENERIC_DESTINATIONS:
        return None
    ranked = {}
    uncertain = any(contains(clean,p) for p in ('tal vez','no estoy seguro','no se si','quizas','creo que'))
    if uncertain and action.startswith('no_match'):
        return Guidance('Antes de indicarte un procedimiento, ¿puedes confirmar qué observas en el equipo?',state,'clarification','low')
    if uncertain:
        return None
    for dest,phrases,reply in _candidates(nodes,state):
        if not reply or '[NUMERO_TICKET]' in reply:
            continue
        # Do not advance on phrases that describe a possibility or are negated.
        scores = [len(p.split()) for p in phrases if contains(clean,p) and not any(contains(clean,prefix+p) for prefix in ('no es ','no esta ','no tiene ','no hay '))]
        if scores and max(scores)>=2:
            score=max(scores)
            if dest not in ranked or score>ranked[dest][0]:
                ranked[dest]=(score,reply)
    # Conservative example-based classifier only when no exact phrase matched.
    # Competing labels or uncertain results stay in the clarification path.
    if not ranked and len(clean.split()) <= 60 and not any(w in clean.split() for w in ('quizas','supongo','parece','posible')):
        fuzzy = {}
        for dest,phrases,reply in _candidates(nodes,state):
            if not reply or '[NUMERO_TICKET]' in reply:
                continue
            score = max((_similarity(clean,p) for p in phrases if len(p.split())>=2),default=0.0)
            if score >= .82 and (dest not in fuzzy or score>fuzzy[dest][0]):
                fuzzy[dest]=(score,reply)
        choices=sorted(fuzzy.items(),key=lambda item:item[1][0],reverse=True)
        if choices and (len(choices)==1 or choices[0][1][0]-choices[1][1][0]>=.12):
            dest,(_,reply)=choices[0]
            return Guidance('Entiendo. Revisemos ese síntoma.\n\n'+reply,dest,'example_classifier:'+dest,'medium')
        if len(choices)>1:
            return Guidance('Para no indicarte un procedimiento equivocado, ¿qué síntoma observas exactamente?',state,'clarification','low')
    ordered=sorted(ranked.items(),key=lambda item:item[1][0],reverse=True)
    if len(ordered)==1 or (len(ordered)>1 and ordered[0][1][0]>=ordered[1][1][0]+2):
        dest,(_,reply)=ordered[0]
        # The selected response is the exact active-tree instruction, not a fabricated procedure.
        return Guidance('Entiendo, vamos a revisarlo.\n\n'+reply,dest,'active_tree:'+dest,'high')
    if len(ordered)>1:
        return Guidance('Veo más de un posible síntoma. ¿Cuál es el problema principal que necesitas resolver primero?',state,'clarification','low')
    if state in INTAKE and action.startswith('no_match'):
        approved=_approved_answer(db,company_id,raw)
        if approved:
            point,reply=approved
            return Guidance('Encontré un procedimiento aprobado para este síntoma:\n\n'+reply+'\n\n¿Qué resultado observas después de la revisión?',state,'approved:'+str(point),'high')
    if not action.startswith('no_match'):
        return None
    if state in INTAKE:
        if any(contains(clean,p) for p in ('no funciona','no sirve','esta fallando','sigue igual','tengo una falla')):
            question='¿Qué equipo presenta la falla y qué observas exactamente cuando intentas usarlo?'
        elif any(contains(clean,p) for p in ('no pude','ya intente','ya lo hice','sigue sin funcionar')):
            question='¿Qué paso realizaste y qué resultado apareció? Si no puedes continuar, escribe ASESOR.'
        else:
            question='¿Qué equipo está afectado y cuál es el síntoma concreto: no enciende, muestra información incorrecta o aparece un error?'
    else:
        question='Para continuar con la revisión, dime qué observas en este paso: ¿qué cambió o qué mensaje aparece?'
    if normalized(question) in _recent_question(db,conversation_id):
        question='No quiero hacerte repetir la revisión. Si puedes, indica el mensaje exacto del error; si necesitas atención humana, escribe ASESOR.'
    return Guidance(question,state,'clarification','low')
