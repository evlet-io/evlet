"""Attachment storage on the local file system (LocalFileStorage) and in SQLite: transactions, collection and failing closed."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError
import os
import threading

import pytest

from evlet import Database, LocalFileStorage, SQLiteStorage, StorageError
from examples.playground.models import registry
from support import client


def store(secured, tmp_path):
    storage = LocalFileStorage(tmp_path / 'files')
    storage.initialize(secured.database)
    secured.business.storage = storage
    return storage


def project(c, title='Project', attachment=None):
    """A Playground project and, if given, one attachment (name, base64 content)."""
    pid = c('POST', '/api/project', {'title': title})[1]['id']
    if attachment:
        assert c('POST', f'/api/project/{pid}/attachments', {'name': attachment[0], 'content': attachment[1]})[0] == 201
    return pid


@pytest.fixture
def other(tmp_path):
    database = Database(tmp_path / 'other.sqlite3', registry)
    database.initialize()
    yield database
    database.close()


def test_blob_attachments_stay_readable_after_moving_to_files(secured, tmp_path):
    c = client(secured)
    pid = project(c, 'Old project', ('old.txt', 'b2xk'))
    storage = store(secured, tmp_path)
    assert c('GET', f'/api/project/{pid}/attachments/1')[1] == b'old'
    assert c('POST', f'/api/project/{pid}/attachments', {'name': 'new.txt', 'content': 'bmV3'})[0] == 201
    assert c('GET', f'/api/project/{pid}/attachments')[1]['items'] == [{'id': 1, 'name': 'old.txt', 'size': 3}, {'id': 2, 'name': 'new.txt', 'size': 3}]
    assert c('GET', f'/api/project/{pid}/attachments/2')[1] == b'new'
    assert c('DELETE', f'/api/project/{pid}/attachments/2')[0] == 204
    assert c('GET', f'/api/project/{pid}/attachments/2')[0] == 404
    assert storage.collect() == 1
    assert c('GET', f'/api/project/{pid}/attachments/1')[1] == b'old'


def test_rolled_back_files_and_deleted_records_are_collected(secured, tmp_path):
    storage = store(secured, tmp_path)
    with pytest.raises(RuntimeError):
        with secured.database.transaction() as tx:
            storage.add(tx, 'project', 1, 'rollback.txt', b'never committed')
            raise RuntimeError('abort')
    assert storage.collect() == 1
    c = client(secured)
    pid = project(c, attachment=('file.txt', 'YWJj'))
    assert storage.collect() == 0
    assert c('DELETE', f'/api/project/{pid}')[0] == 204
    assert storage.collect() == 1


def test_a_storage_root_belongs_to_one_database(secured, tmp_path, other):
    storage = store(secured, tmp_path)
    with pytest.raises(StorageError):
        LocalFileStorage(storage.root).initialize(other)
    SQLiteStorage().initialize(other)
    with other.transaction() as tx:
        with pytest.raises(StorageError):
            storage.add(tx, 'project', 1, 'wrong.txt', b'wrong database')
    assert storage.collect() == 0


def test_missing_or_linked_files_and_bad_keys_fail_closed(secured, tmp_path):
    storage = store(secured, tmp_path)
    c = client(secured)
    pid = project(c, attachment=('file.txt', 'YWJj'))
    with secured.database._connection() as connection:
        row = connection.execute('SELECT * FROM evlet_attachments').fetchone()
    path = storage.root / row['storage_key']
    path.unlink()
    assert c('GET', f'/api/project/{pid}/attachments/1')[0] == 503
    secret = tmp_path / 'private.txt'
    secret.write_text('private')
    path.symlink_to(secret)
    status, data, _ = c('GET', f'/api/project/{pid}/attachments/1')
    assert status == 503 and str(secret) not in str(data) and 'private' not in str(data)
    with secured.database.transaction() as tx:
        tx.connection.execute('UPDATE evlet_attachments SET storage_key=?', ('../private.txt',))
    assert c('GET', f'/api/project/{pid}/attachments/1')[0] == 503
    with pytest.raises(StorageError):
        SQLiteStorage().read(row)
    # A damaged store marker makes uploads unavailable instead of writing somewhere unchecked.
    (storage.root / '.evlet-store').write_bytes(b'\xff')
    assert c('POST', f'/api/project/{pid}/attachments', {'name': 'file.txt', 'content': 'YWJj'})[0] == 503


def test_a_failed_file_write_commits_no_metadata(secured, tmp_path, monkeypatch):
    store(secured, tmp_path)
    c = client(secured)
    pid = project(c)
    real_open = os.open

    def fail(path, flags, *args):
        if flags & os.O_CREAT:
            raise OSError('disk full')
        return real_open(path, flags, *args)
    monkeypatch.setattr(os, 'open', fail)
    assert c('POST', f'/api/project/{pid}/attachments', {'name': 'file.txt', 'content': 'YWJj'})[0] == 503
    assert c('GET', f'/api/project/{pid}/attachments')[1]['items'] == []


def test_linked_roots_and_markers_are_refused(secured, tmp_path):
    directory = tmp_path / 'real'
    directory.mkdir()
    linked = tmp_path / 'linked'
    linked.symlink_to(directory, target_is_directory=True)
    with pytest.raises(StorageError):
        LocalFileStorage(linked).initialize(secured.database)
    (directory / '.evlet-store').symlink_to(tmp_path / 'missing')
    with pytest.raises(StorageError):
        LocalFileStorage(directory).initialize(secured.database)


def test_an_old_attachment_table_keeps_its_rows_and_bytes(tmp_path):
    database = Database(tmp_path / 'old.sqlite3', registry)
    database.initialize()
    with database.transaction() as tx:
        tx.connection.execute('CREATE TABLE evlet_attachments (id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT NOT NULL, record_id INTEGER NOT NULL, name TEXT NOT NULL, content BLOB NOT NULL)')
        tx.connection.execute('INSERT INTO evlet_attachments(model,record_id,name,content) VALUES (?,?,?,?)', ('project', 4, 'original.txt', b'original bytes'))
    storage = LocalFileStorage(tmp_path / 'files')
    storage.initialize(database)
    with database._connection() as connection:
        row = connection.execute('SELECT * FROM evlet_attachments').fetchone()
        assert row['id'] == 1 and row['record_id'] == 4 and row['storage_key'] is None
        assert storage.read(row) == b'original bytes'
    database.close()


def test_collection_waits_for_an_upload_to_commit(secured, tmp_path):
    storage = store(secured, tmp_path)
    attempted = threading.Event()

    def collect():
        attempted.set()
        return storage.collect()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with secured.database.transaction() as tx:
            file_id = storage.add(tx, 'project', 1, 'upload.txt', b'in flight')
            result = pool.submit(collect)
            assert attempted.wait(timeout=10)
            with pytest.raises(TimeoutError):
                result.result(timeout=0.05)
        assert result.result(timeout=10) == 0
    with secured.database._connection() as connection:
        assert storage.read(connection.execute('SELECT * FROM evlet_attachments WHERE id=?', (file_id,)).fetchone()) == b'in flight'
