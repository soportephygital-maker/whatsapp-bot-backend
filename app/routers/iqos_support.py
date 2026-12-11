from copy import deepcopy

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import require_admin
from ..database import get_db
from ..models import AuditLog, Company, GlobalSetting, User
from ..services.company_routing import normalize
from ..services.iqos_tree import iqos_decision_tree

router = APIRouter(prefix='/api/empresas', tags=['iqos-support'])
IQOS_TEMPLATE_MARKER = 'iqos_support_tree_v1_applied'


def _looks_like_iqos(company: Company) -> bool:
    text = normalize(f'{company.company_key} {company.name}')
    return 'iqos' in text or 'seven cck' in text


def ensure_iqos_template(db: Session) -> bool:
    marker = db.get(GlobalSetting, IQOS_TEMPLATE_MARKER)
    if marker and isinstance(marker.value, dict) and marker.value.get('applied'):
        return False

    changed = False
    companies = db.query(Company).all()
    applied_ids = []
    for company in companies:
        if not _looks_like_iqos(company):
            continue
        company.decision_tree = iqos_decision_tree()
        applied_ids.append(company.id)
        changed = True

    if changed:
        if marker:
            marker.value = {'applied': True, 'company_ids': applied_ids, 'version': 1}
            marker.updated_by = 'system'
        else:
            db.add(GlobalSetting(
                key=IQOS_TEMPLATE_MARKER,
                value={'applied': True, 'company_ids': applied_ids, 'version': 1},
                updated_by='system',
            ))
        db.commit()
    return changed


@router.post('/{company_key}/plantilla-iqos')
def apply_iqos_template(
    company_key: str,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    company = db.query(Company).filter(Company.company_key == company_key).first()
    if not company:
        raise HTTPException(status_code=404, detail='Empresa no encontrada')
    company.decision_tree = iqos_decision_tree()
    db.add(AuditLog(
        username=admin.username,
        action='aplicar_plantilla_iqos',
        entity='company',
        entity_id=company_key,
        details={'template': 'iqos_support_v1'},
    ))
    db.commit()
    return {'status': 'ok', 'structure': company.decision_tree}


def align_iqos_equipment_choices(tree: dict) -> dict:
    """Correct the two known equipment menus without replacing custom trees."""
    updated = deepcopy(tree)
    nodes = updated.get('nodos') or {}
    root = nodes.get(updated.get('nodo_raiz', 'inicio')) or {}
    expected = {
        'corner_equipo': ['pantalla_estado', 'audio_fuerte', 'sensores_tipo'],
        'isla_equipo': ['pantalla_estado', 'audio_fuerte', 'sensores_tipo', 'tableta_tipo'],
    }
    labels = {'pantalla_estado':'Pantalla', 'audio_fuerte':'Audio',
              'sensores_tipo':'Sensores / interacciones', 'tableta_tipo':'Tableta'}
    for parent in root.get('opciones', []):
        key = parent.get('siguiente')
        if key not in expected:
            continue
        order = expected[key]
        # Only repair the exact menu layout reported in production. If an
        # administrator has changed its wording/order, leave it untouched.
        advertised = '\n'.join(f'{i}) {labels[dest]}' for i,dest in enumerate(order,1))
        if advertised not in str(parent.get('respuesta') or ''):
            continue
        node = nodes.get(key) or {}
        options = node.get('opciones') or []
        by_dest = {o.get('siguiente'):o for o in options if isinstance(o,dict)}
        if not all(dest in by_dest for dest in order):
            continue
        extras = [o for o in options if o.get('siguiente') not in labels]
        aligned = []
        for i,dest in enumerate(order,1):
            option = dict(by_dest[dest])
            commands = [v.strip() for v in str(option.get('comando') or '').split(',') if v.strip() and not v.strip().isdigit()]
            option['comando'] = ', '.join([str(i),*commands])
            aligned.append(option)
        node['opciones'] = aligned + extras
        node['mensaje'] = '¿Qué equipo presenta el problema?\n' + advertised
    return updated


def ensure_iqos_guided_alignment(db: Session) -> bool:
    marker_key = 'iqos_guided_alignment_v181'
    if db.get(GlobalSetting, marker_key):
        return False
    backups = {}
    for company in db.query(Company).all():
        if not _looks_like_iqos(company):
            continue
        original = company.decision_tree or {}
        updated = align_iqos_equipment_choices(original)
        if original != updated:
            backups[str(company.id)] = original
            company.decision_tree = updated
    db.add(GlobalSetting(key=marker_key, value={'original_trees': backups, 'applied': True}, updated_by='system'))
    db.commit()
    return bool(backups)
