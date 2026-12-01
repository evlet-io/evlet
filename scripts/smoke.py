"""Exercise the real running API. Each run creates, validates, and removes a uniquely named workflow."""

import argparse
import base64
import getpass
import os
import secrets
from http.cookiejar import CookieJar
import json
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPCookieProcessor
from urllib.parse import urlencode
from uuid import uuid4


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument('--setup', action='store_true', help='Create a temporary initial administrator in an empty disposable database')
    args = parser.parse_args()
    base = args.base_url.rstrip("/")

    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    csrf = ''

    def request(path, data=None, expected=200, method=None, if_match=None):
        body = None if data is None else json.dumps(data).encode()
        headers = {"Content-Type": "application/json", "X-Evlet-Request": "1", "X-CSRF-Token": csrf}
        if if_match:
            headers["If-Match"] = if_match
        req = Request(base + path, data=body, method=method, headers=headers)
        try:
            response = opener.open(req, timeout=10)
        except HTTPError as exc:
            response = exc
        with response:
            payload = None if response.status == 204 else json.load(response)
            check(response.status == expected, f"{path}: expected {expected}, got {response.status}: {payload}")
            return payload

    def etag(path):
        """The record's current ETag: a calculated document's update sends it as If-Match."""
        req = Request(base + path, headers={"X-Evlet-Request": "1", "X-CSRF-Token": csrf})
        with opener.open(req, timeout=10) as response:
            return response.headers["ETag"]

    check(request("/health") == {"status": "ok"}, "Health check failed")
    state = request('/api/auth/session')
    if args.setup:
        check(state.get('setup'), '--setup requires an empty disposable account database')
        username, password = 'smoke-admin', secrets.token_urlsafe(32)
        request('/api/auth/setup', {'username': username, 'password': password}, 201)
    else:
        username = os.environ.get('EVLET_USERNAME') or input('Username: ')
        password = os.environ.get('EVLET_PASSWORD') or getpass.getpass('Password: ')
    csrf = request('/api/auth/login', {'username': username, 'password': password})['csrf']
    schema = request("/api/schema")
    check(schema["version"] == 1 and schema["ui_version"] == 1, "Unexpected schema version")
    expected = {"customer", "invoice", "payment", "ledgerentry", "project", "projecttask", "item", "item_prices",
                "item_barcodes", "employee", "employee_skills", "employee_skill_levels", "expense", "expense_receipts", "expense_splits"}
    check(expected <= {item["name"] for item in schema["models"]}, "Missing Playground models")
    suffix = uuid4().hex[:12]
    customer = request("/api/customer", {"customer_name": f"Smoke {suffix}"}, 201)
    check(customer["title"] == f"Smoke {suffix}" and isinstance(customer["id"], str), "Customer title or text id missing")
    invoice = request("/api/invoice", {
        "customer": customer["id"], "reference": f"SMOKE-INV-{suffix}", "total": "123.45",
    }, 201)
    payment = request("/api/payment", {
        "invoice": invoice["id"], "reference": f"SMOKE-PAY-{suffix}", "amount": "123.45",
    }, 201)
    check(invoice["total"] == "123.45" and payment["amount"] == "123.45", "Currency lost precision")
    check(request(f'/api/customer/{customer["id"]}')["customer_name"] == customer["customer_name"], "Customer read failed")
    check(request(f'/api/payment/{payment["id"]}') == payment, "Payment read failed")
    check(request("/api/customer?limit=1")["items"][0]["id"] == customer["id"], "Paginated list failed")
    error = request("/api/customer", {"customer_name": ""}, 422)
    check("customer_name" in error["fields"], "Missing field validation")
    request("/api/invoice", {"customer": 2**63-1, "reference": f"ORPHAN-{suffix}", "total": "1.00"}, 404)
    updated = request(f'/api/invoice/{invoice["id"]}', {
        'total': '124.56', 'posting_date': '2026-10-28', 'status': 'sent', 'tax_rate': '5.1234',
    }, method='PATCH', if_match=etag(f'/api/invoice/{invoice["id"]}'))
    check(updated['total'] == '124.56' and updated['tax_rate'] == '5.1234', 'Update lost precision')
    query = urlencode({'filters': json.dumps({'invoice': invoice['id']}), 'order_by': 'amount'})
    check(request('/api/payment?' + query)['items'][0]['id'] == payment['id'], 'Relationship query failed')
    project = request('/api/project', {'title': f'Project {suffix}', 'customer': customer['id'], 'budget': '5000.55'}, 201)
    check(project['docstate'] == 'planned' and project['progress'] == 0, 'Generated form defaults failed')
    view = next(model for model in schema['models'] if model['name'] == 'project')
    check(view['title_field'] == 'title' and 'budget' in view['list_fields'], 'Missing generated view metadata')
    # A project is a State document: every write carries its current ETag.
    path = f'/api/project/{project["id"]}'
    project = request(path, {'progress': 30, 'notes': 'Partial update'}, method='PATCH', if_match=etag(path))
    check(project['budget'] == '5000.55' and project['progress'] == 30, 'Partial project update lost data')
    request(path, {'progress': 101}, 422, 'PATCH', if_match=etag(path))
    page = request('/api/project?' + urlencode({'q': suffix, 'filters': json.dumps({'progress__gte': 30}), 'limit': 1}))
    check(page['total'] == 1 and page['items'][0]['id'] == project['id'], 'Search, filter, or count failed')
    project = request(path, {'children': {'tasks': [{'title': 'Verify', 'done': False}]}}, method='PATCH', if_match=etag(path))
    request(path + '/moves/start', {}, if_match=etag(path))
    # Attach while the project is open: a done project is locked.
    attachment = request(path + '/attachments', {'name': 'smoke.txt', 'content': base64.b64encode(b'private smoke file').decode()}, 201)
    check(request(path + '/attachments')['items'][0]['id'] == attachment['id'], 'Attachment read failed')
    request(path + '/moves/complete', {}, 422, if_match=etag(path))
    tasks = [{**row, 'done': True} for row in project['children']['tasks']]
    request(path, {'children': {'tasks': tasks}}, method='PATCH', if_match=etag(path))
    completed = request(path + '/moves/complete', {}, if_match=etag(path))
    check(completed['docstate'] == 'done' and completed['progress'] == 100, 'Transactional action failed')
    # A done project is locked, so it stays, and so does the customer it links to.
    request(path, expected=409, method='DELETE', if_match=etag(path))
    request(f'/api/customer/{customer["id"]}', expected=409, method='DELETE', if_match=etag(f'/api/customer/{customer["id"]}'))
    request(f'/api/payment/{payment["id"]}', expected=204, method='DELETE')
    request(f'/api/invoice/{invoice["id"]}', expected=204, method='DELETE', if_match=etag(f'/api/invoice/{invoice["id"]}'))
    request(f'/api/invoice/{invoice["id"]}', expected=404)
    request('/api/auth/logout', {}, 204)
    print("Live smoke passed: sign-in, children, actions, attachments, sign-out; generated metadata, Project CRUD, search/filter/count; updates, typed fields, relationship queries, protected deletes, cleanup; health, schema, Customer → Invoice → Payment, reads, pagination, validation, foreign keys")


if __name__ == "__main__":
    main()
