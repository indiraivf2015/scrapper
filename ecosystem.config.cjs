module.exports = {
  apps: [{
    name: 'seo-connect',
    script: '.venv/bin/python',
    interpreter: 'none',
    args: 'server.py --host 127.0.0.1 --port 3103',
    cwd: '/home/helpdesk_admin/organization/seo-keyword',
    env: { ALLOWED_HOSTS: 'seo-connect.indiraivf.in', PYTHONUNBUFFERED: '1', TZ: 'Asia/Kolkata' },
  }],
};
