"""Local appliance-service demonstration. Run python app.py, then localhost:5000."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path
import csv
import io
import os
import re
import secrets
import time

from flask import Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.exceptions import SecurityError
from core import DomainError, ServiceDesk, initialize

ROOT = Path(__file__).resolve().parent
VIEWS = {'dashboard', 'jobs', 'catalog', 'assets', 'schedule', 'parts', 'reports'}


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=ROOT / '.local' / 'service.sqlite3', MODEL_CSV=ROOT / 'data' / 'models.csv',
        MAX_CONTENT_LENGTH=64 * 1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        TRUSTED_HOSTS=['localhost', '127.0.0.1', '[::1]'],
    )
    if test_config:
        app.config.update(test_config)
    db_path = Path(app.config['DATABASE'])
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if not app.config.get('SECRET_KEY'):
        key_path = db_path.parent / '.session-key'
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'w') as handle:
                handle.write(secrets.token_hex(32))
        app.config['SECRET_KEY'] = key_path.read_text().strip()
    initialize(db_path, app.config['MODEL_CSV'])
    desk = ServiceDesk(db_path)
    app.extensions['service_desk'] = desk
    failures = {}

    @app.before_request
    def context_and_csrf():
        g.user = None
        if 'user_id' in session:
            try:
                g.user = desk.user(session['user_id'])
            except DomainError:
                session.clear()
        session.setdefault('csrf_token', secrets.token_hex(32))
        if request.method == 'POST':
            value = request.form.get('csrf_token', '')
            if not value or not secrets.compare_digest(value, session['csrf_token']):
                abort(400, description='This form expired. Reload the page and try again.')

    @app.after_request
    def headers(response):
        response.headers['Content-Security-Policy'] = "default-src 'self'; style-src 'self'; script-src 'none'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.context_processor
    def helpers():
        return {'csrf_token': session.get('csrf_token'), 'new_key': lambda: secrets.token_urlsafe(24)}

    @app.template_filter('money')
    def money(value):
        value = int(value or 0)
        return f'${value // 100:,}.{value % 100:02d}'

    @app.template_filter('label')
    def label(value):
        return str(value).replace('_', ' ').capitalize()

    def signed_in(function):
        @wraps(function)
        def wrapper(*args, **kwargs):
            if g.user is None:
                return redirect(url_for('login'))
            return function(*args, **kwargs)
        return wrapper

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if request.method == 'POST':
            identity, now = request.remote_addr or 'local', time.monotonic()
            attempts = [t for t in failures.get(identity, []) if now - t < 300]
            if len(attempts) >= 10:
                return render_template('login.html', error='Too many attempts. Try again in five minutes.'), 429
            user = desk.authenticate(request.form.get('username', ''), request.form.get('password', ''))
            if user is None:
                failures[identity] = attempts + [now]
                return render_template('login.html', error='Username or password did not match.'), 401
            failures.pop(identity, None)
            session.clear()
            session.update(user_id=user['id'], csrf_token=secrets.token_hex(32))
            session.permanent = True
            return redirect(url_for('page', view='dashboard'))
        return render_template('login.html')

    @app.post('/logout')
    def logout():
        session.clear()
        return redirect(url_for('login'))

    @app.get('/')
    @signed_in
    def home():
        return redirect(url_for('page', view='dashboard'))

    def page_context():
        snap = desk.snapshot(g.user['id'])
        snap['model_map'] = {r['model_id']: r for r in snap['models']}
        snap['customer_map'] = {r['id']: r for r in snap['customers']}
        snap['asset_map'] = {r['id']: r for r in snap['appliances']}
        snap['user_map'] = {r['id']: r for r in snap['users']}
        snap['part_map'] = {r['id']: r for r in snap['parts']}
        snap['technicians'] = [u for u in snap['users'] if u['role'] == 'technician' and u.get('active', 1)]
        snap['counts'] = Counter(j['status'] for j in snap['jobs'])
        snap['category_counts'] = Counter(m['category'] for m in snap['models'])
        snap['open_count'] = sum(j['status'] not in {'completed', 'invoiced', 'cancelled'} for j in snap['jobs'])
        snap['reserved_count'] = sum(r['quantity'] for r in snap['reservations'] if r['status'] == 'held')
        snap['paid_cents'] = sum(i['total_cents'] for i in snap['invoices'] if i['status'] == 'paid')
        return snap

    @app.get('/view/<view>')
    @signed_in
    def page(view):
        if view not in VIEWS:
            abort(404)
        if view == 'reports' and g.user['role'] != 'manager':
            abort(403)
        ctx = page_context()
        q = request.args.get('q', '').strip()[:100]
        category = request.args.get('category', '')
        status = request.args.get('status', '')
        matching = [m for m in ctx['models'] if (not category or m['category'] == category)
                    and q.casefold() in f"{m['brand']} {m['model_number']} {m['model_id']}".casefold()]
        page_value = request.args.get('page', '1')
        page_number = max(1, int(page_value)) if re.fullmatch(r'[0-9]{1,6}', page_value) else 1
        total_pages = max(1, (len(matching) + 24) // 25)
        page_number = min(page_number, total_pages)
        ctx.update(view=view, query=q, category=category, status=status,
                   catalog_rows=matching[(page_number-1)*25:page_number*25], catalog_total=len(matching),
                   page_number=page_number, total_pages=total_pages,
                   selected_model=ctx['model_map'].get(request.args.get('model_id', '')),
                   filtered_jobs=[j for j in sorted(ctx['jobs'], key=lambda j:j['id'], reverse=True) if not status or j['status'] == status],
                   reconciliation=desk.reconcile(g.user['id']) if view == 'reports' else None)
        return render_template('workspace.html', **ctx)

    @app.get('/jobs/<int:job_id>')
    @signed_in
    def job_detail(job_id):
        ctx = page_context()
        job = next((j for j in ctx['jobs'] if j['id'] == job_id), None)
        if job is None:
            abort(404)
        estimates = sorted([e for e in ctx['estimates'] if e['job_id'] == job_id], key=lambda x:x['version'], reverse=True)
        ctx.update(view='jobs', job=job, job_estimates=estimates, latest_estimate=estimates[0] if estimates else None,
                   job_appointments=[a for a in ctx['appointments'] if a['job_id'] == job_id],
                   job_reservations=[r for r in ctx['reservations'] if r['job_id'] == job_id],
                   job_invoice=next((i for i in ctx['invoices'] if i['job_id'] == job_id), None))
        qualified_ids = {s['user_id'] for s in ctx.get('skills', []) if s['category'] == job['category']}
        ctx['technicians'] = [t for t in ctx['technicians'] if t['id'] in qualified_ids]
        return render_template('job.html', **ctx)

    def integer(field):
        value = request.form.get(field, '')
        if not re.fullmatch(r'\d{1,10}', value):
            raise DomainError(f'{field.replace("_", " ")} must be a whole number.')
        return int(value)

    def payload_for(action):
        fields = {
            'create_customer': ([], ['name']), 'create_asset': (['customer_id'], ['model_id','serial']),
            'open_job': (['appliance_id'], ['issue']),
            'schedule': (['job_id','technician_id'], ['start_at','end_at']),
            'approve': (['job_id','estimate_id'], ['approval_note']),
            'reserve_parts': (['job_id'], []), 'complete': (['job_id'], ['notes']),
            'invoice': (['job_id'], []), 'pay_invoice': (['invoice_id'], ['reference']),
            'cancel': (['job_id'], ['reason']), 'receive_stock': (['part_id','quantity'], ['reference']),
        }
        if action == 'estimate':
            amount = request.form.get('labor_amount', '')
            if not re.fullmatch(r'\d{1,6}(\.\d{1,2})?', amount):
                raise DomainError('Labor must be a USD amount with at most two decimal places.')
            try:
                cents = int(Decimal(amount) * 100)
            except (InvalidOperation, ValueError):
                raise DomainError('Enter a valid labor amount.') from None
            ids, quantities = request.form.getlist('part_id'), request.form.getlist('quantity')
            if len(ids) != len(quantities) or len(ids) > 20:
                raise DomainError('Invalid parts list.')
            parts = []
            for part_id, qty in zip(ids, quantities):
                if not re.fullmatch(r'\d{1,10}', part_id) or not re.fullmatch(r'\d{1,3}', qty):
                    raise DomainError('Part IDs and quantities must be whole numbers.')
                if int(qty):
                    parts.append({'part_id':int(part_id), 'quantity':int(qty)})
            return {'job_id':integer('job_id'), 'labor_cents':cents, 'parts':parts,
                    'diagnosis':request.form.get('diagnosis', '')}
        if action not in fields:
            abort(404)
        numbers, strings = fields[action]
        return {**{k:integer(k) for k in numbers}, **{k:request.form.get(k, '') for k in strings}}

    @app.post('/action/<action>')
    @signed_in
    def action(action):
        payload = {}
        try:
            payload = payload_for(action)
            result = desk.execute(g.user['id'], action, payload, request.form.get('request_key', ''))
            flash(f'{action.replace("_", " ").capitalize()} saved.', 'success')
            if action == 'open_job':
                return redirect(url_for('job_detail', job_id=result['id']))
        except DomainError as exc:
            flash(str(exc), 'error')
        if payload.get('job_id'):
            return redirect(url_for('job_detail', job_id=payload['job_id']))
        destination = {'create_customer':'assets','create_asset':'assets','receive_stock':'parts','pay_invoice':'jobs'}.get(action, 'jobs')
        return redirect(url_for('page', view=destination))

    @app.get('/export/jobs.csv')
    @signed_in
    def export_jobs():
        if g.user['role'] not in {'manager', 'dispatcher'}:
            abort(403)
        fields = ['id','customer_name','brand','model_number','category','issue','status','technician_id']
        output = io.StringIO(newline='')
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        for job in desk.snapshot(g.user['id'])['jobs']:
            row = {}
            for key in fields:
                value = job.get(key, '')
                if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
                    value = "'" + value
                row[key] = value
            writer.writerow(row)
        return Response(output.getvalue(), mimetype='text/csv', headers={'Content-Disposition':'attachment; filename=service_jobs.csv'})

    @app.errorhandler(DomainError)
    def domain_error(error):
        return render_template('error.html', message=str(error)), 400

    @app.errorhandler(SecurityError)
    def invalid_host(error):
        # Host rejection happens before Flask can build URLs for a template.
        return Response('Untrusted host. Open http://127.0.0.1:5000 locally.', status=400, mimetype='text/plain')

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def http_error(error):
        return render_template('error.html', message=error.description), error.code

    return app


if __name__ == '__main__':
    create_app().run(host='127.0.0.1', port=5000, debug=False)
