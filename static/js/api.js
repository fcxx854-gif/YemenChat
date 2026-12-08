window.Wasl = window.Wasl || {};

Wasl.api = async function (path, method = 'GET', body = null) {
    const opts = { method, headers: { 'Content-Type': 'application/json' } };
    if (Wasl.state.token) opts.headers['Authorization'] = `Bearer ${Wasl.state.token}`;
    if (body !== null) opts.body = JSON.stringify(body);
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || 'حدث خطأ في الاتصال');
    return data;
};
