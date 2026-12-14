"""Automatic task binding must not create configurations that the editor cannot save."""
import pytest
from sqlalchemy import select

from app.models import AuditEvent
from app.models.gradebook import GradebookCategory, GradebookColumn
from app.models.teaching import OfferingExperiment
from app.services import gradebook_service as grades
import test_gradebook_templates as templates

book = templates.book


def configure(client, book, labs):
    config = grades.default_config()
    category = next(row for row in config if row['key'] == 'labs')
    category['columns'] = [dict(category['columns'][0], key=f'lab-{i}', title=f'实验 {i}') for i in range(labs)]
    return templates.save(client, book, config, 0)


def assert_full(response):
    assert response.status_code == 409, response.text
    assert response.json()['detail']['code'] == 'GRADEBOOK_CATEGORY_FULL'


def reactivate(client, book, url, target):
    confirm = client.put(url, headers=book.headers, json=target)
    assert confirm.status_code == 409 and confirm.json()['detail']['code'] == 'GRADEBOOK_BINDING_CONFIRM'
    token = confirm.json()['detail']['fields']['confirmation'][0]
    assert client.put(url, headers=book.headers, json={**target, 'confirmation': token}).status_code == 200


def test_full_category_blocks_new_release_atomically_but_allows_republish(client, book, db_session_factory):
    configure(client, book, 29)
    ident, module = templates.release_experiment(client, db_session_factory, book)
    full = templates.read(client, book)
    url = f'/api/v1/offerings/{book.offering}/experiments'
    data = {'entry_kind': 'module', 'entry_id': module, 'status': 'published',
            'gradebook_binding': {'enabled': True, 'category_key': 'labs'}}
    replay = client.post(url, headers=book.headers, json=data)
    assert replay.status_code == 200 and replay.json()['id'] == ident

    another = templates.make_module(db_session_factory, book.teacher.id, name='另一实验')
    data['entry_id'] = another
    assert_full(client.post(url, headers=book.headers, json=data))
    after = templates.read(client, book)
    assert (after['revision'], after['config']) == (full['revision'], full['config'])
    with db_session_factory() as db:
        assert db.scalar(select(OfferingExperiment.id).where(
            OfferingExperiment.offering_id == book.offering, OfferingExperiment.entry_kind == 'module',
            OfferingExperiment.entry_id == another)) is None
        releases = db.scalars(select(AuditEvent).where(AuditEvent.action == 'offering.experiment.release',
                                                      AuditEvent.target_id == str(book.offering)))
        assert all(row.changes['entry_id'] != another for row in releases)
    data['gradebook_binding'] = {'enabled': False}
    assert client.post(url, headers=book.headers, json=data).status_code == 200
    templates.save(client, book, after['config'], after['revision'])


def test_no_move_or_reactivation_into_full_category(client, book, db_session_factory):
    configure(client, book, 30)
    ident, _ = templates.release_experiment(client, db_session_factory, book, category_key='regular')
    url = f'{templates.API}/offerings/{book.offering}/binding/experiment/{ident}'
    full = templates.read(client, book)
    target = {'enabled': True, 'category_key': 'labs'}
    assert_full(client.put(url, headers=book.headers, json=target))
    assert templates.read(client, book)['revision'] == full['revision']
    assert client.put(url, headers=book.headers, json={'enabled': False}).status_code == 200
    disabled = templates.read(client, book)
    assert_full(client.put(url, headers=book.headers, json=target))
    assert templates.read(client, book)['revision'] == disabled['revision']

    # 腾出一个名额后重新启用仍走原有二次确认。
    next(row for row in disabled['config'] if row['key'] == 'labs')['columns'].pop()
    templates.save(client, book, disabled['config'], disabled['revision'])
    reactivate(client, book, url, target)
    restored = templates.read(client, book)
    templates.save(client, book, restored['config'], restored['revision'])


@pytest.mark.parametrize('correction', [{'enabled': False}, {'enabled': True, 'category_key': 'regular'}])
def test_legacy_overflow_can_still_be_corrected(client, book, db_session_factory, correction):
    configure(client, book, 29)
    ident, _ = templates.release_experiment(client, db_session_factory, book)
    with db_session_factory() as db:
        gradebook = grades.book_for(db, book.offering)
        category = db.scalar(select(GradebookCategory).where(
            GradebookCategory.gradebook_id == gradebook.id, GradebookCategory.key == 'labs'))
        db.add(GradebookColumn(gradebook_id=gradebook.id, category_id=category.id,
                               key='legacy', title='历史分项', position=31))
        db.commit()
    url = f'{templates.API}/offerings/{book.offering}/binding/experiment/{ident}'
    assert client.put(url, headers=book.headers, json=correction).status_code == 200
    fixed = templates.read(client, book)
    assert len(next(row['columns'] for row in fixed['config'] if row['key'] == 'labs')) == 30
    fixed = templates.save(client, book, fixed['config'], fixed['revision'])
    if not correction['enabled']:
        # 历史分项被停用后不占用自己的名额；只在腾出位置后才可重新启用。
        restore = {'enabled': True}
        assert_full(client.put(url, headers=book.headers, json=restore))
        next(row for row in fixed['config'] if row['key'] == 'labs')['columns'].pop()
        templates.save(client, book, fixed['config'], fixed['revision'])
        reactivate(client, book, url, restore)
