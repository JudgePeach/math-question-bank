// Owner controls live only in the settings dialog. Never persist an invitation,
// network address, device list, login link or control state in browser storage.
(() => {
    'use strict';
    const panel = document.getElementById('settings-tab-mobile');
    const el = name => document.getElementById('link' + name);
    const messages = {
        local: '请在这台电脑上通过启动器打开题库。服务重启后，请先保留未保存的输入，再刷新网页。',
        occupied: '旧版 MathBank Link 或另一份题库正在使用手机连接。请在旧助手中按 ⌘Q 退出，或在另一份题库中关闭手机连接，再重新开启。原配对会保留。',
        profile: '无法打开设备记录。原文件已保留，请检查当前用户目录的权限和空间。',
        missingComponent: '缺少手机连接组件。请完整解压带此功能的版本。源码运行时请先按开发说明构建组件。',
        integrity: '通信组件不完整或不可执行，请用可信的原始文件恢复后重试。',
        launch: '系统未能启动通信组件。请检查安全提示和安装目录，确认程序来源后再试。',
        disconnected: '通信组件已退出。请检查系统安全提示或重试，原配对仍会保留。',
        unsupported: '此功能适用于 macOS 和 Windows 64 位桌面题库。',
        preference: '无法保存自动开启设置。请检查用户目录权限，重新打开本页确认状态。',
        missing: '申请已过期或设备已移除，请重新配对。',
        storage: '未能保存设备记录，请检查磁盘空间和目录权限。',
        busy: '请求较多或设备数量已达上限，请稍后重试或移除闲置设备。',
        interface: '这个地址已不可用，请重新选择网卡。',
        offline: '连接尚未就绪，请稍后再开启配对。',
        stale: '手机连接已重新启动，请核对最新的设备列表后操作。',
        stopping: '题库正在关闭。',
        inactive: '手机连接已关闭，请先开启。',
        lost: '暂时无法读取连接状态。请检查本机题库是否仍在运行。'
    };
    const phases = {
        choose: ['待选择', '选择连接方式', '安卓手机与电脑同网时，选好本机地址，点「局域网直连」。外出访问或使用 iPhone 时，请选择「跨网连接」。'],
        localError: ['地址不可用', '请重新选择本机地址', '网卡地址可能已改变，或旧端口被占用。请选择与手机同网的地址，重新直连。'],
        starting: ['连接中', '正在建立连接', '请保持电脑联网，首次连接可能需要一点时间。'],
        retry: ['正在重连', '暂时无法连接私网', '会自动重试，请检查网络和代理设置。'],
        failed: ['连接失败', '私网启动失败', '请检查网络与磁盘空间，再重新开启。'],
        login: ['等待登录', '登录电脑端 Tailscale', '电脑与手机需加入同一个私网。登录完成后回到这里。'],
        approval: ['等待审批', '批准这台电脑加入私网', '请在设备列表中确认名为 mb-desk 的新设备。'],
        dns: ['需要设置', '启用 MagicDNS 和 HTTPS', '在 Tailscale 的 DNS 设置中启用这两项。签发证书会公开节点域名，请避免在名称中使用个人信息。'],
        cert: ['准备证书', '正在验证私网域名', '首次 HTTPS 证书申请可能需要一两分钟。'],
        'cert-error': ['等待重试', '尚未取得证书', '请检查 DNS 设置和网络，允许重试时会自动再试。']
    };
    const scopes = {
        sample: '只可测试连接和演示题，无法读取你的题库。',
        read: '可读题目、配图、解析和已保存的试卷。',
        paper: '可查题、暂存选题、保存正式试卷和导出文件。',
        edit: '可查题、组卷、录入和修改正式题目，以及上传图片。不能删题。',
        ocr: '包括录入和编辑权限。识图前仍需在手机上确认，图片可能发送给外部模型并产生费用。'
    };
    const routes = {lan: '局域网', direct: '直连', peer: '节点中继', derp: 'DERP 中继'};
    const labels = Object.fromEntries(Array.from(el('Scope').options, item => [item.value, item.textContent]));
    let opened = false, busy = false, serial = 0, timer, current, editing;
    let networkKey = '', deviceKey = '', pendingKey = '';
    function notice(message = '') { el('Notice').textContent = message; }
    function warn(message = '') {
        el('Alert').textContent = message;
        el('Alert').hidden = !message;
    }
    function tag(parent, name, text = '', cls = '') {
        const node = document.createElement(name);
        node.className = cls;
        node.textContent = text;
        parent.appendChild(node);
        return node;
    }
    function button(parent, title, action, cls) {
        const node = tag(parent, 'button', title, cls);
        node.type = 'button';
        node.addEventListener('click', action);
        return node;
    }
    function closeGrant(focus = false) {
        if (focus && editing?.trigger.isConnected) editing.trigger.focus();
        editing = null;
        el('Grant').hidden = true;
        el('ScopeLabel').textContent = '题库权限';
    }
    function editGrant(device, trigger) {
        if (busy) return;
        editing = {id: device.id, scope: device.scope, trigger};
        el('Grant').hidden = false;
        el('ScopeLabel').textContent = (device.name || '手机') + ' 的题库权限';
        el('Scope').value = device.scope || 'sample';
        el('ScopeHelp').textContent = scopes[el('Scope').value];
        el('Grant').scrollIntoView({block: 'nearest'});
        el('Scope').focus({preventScroll: true});
    }
    function renderDevice(parent, d, pending) {
        const row = tag(parent, 'div', '', 'ml-device');
        const name = d.name || '手机';
        tag(row, 'strong', name + ' · ' + (d.client === 'Web' ? '浏览器' : '安卓'));
        tag(row, 'p', [d.channel === 'lan' ? '局域网' : '跨网', d.account === '局域网' ? '' : d.account, d.os].filter(Boolean).join(' · '));
        const actions = tag(row, 'div', '', 'ml-row');
        if (pending) {
            tag(actions, 'strong', d.code.slice(0, 3) + ' ' + d.code.slice(3), 'ml-code');
            button(actions, '拒绝', () => act('deny', {id: d.id}));
            button(actions, '允许', () => act('allow', {id: d.id}), 'ml-primary');
            return;
        }
        tag(actions, 'span', labels[d.scope] || labels.sample, 'ml-scope');
        const change = button(actions, '题库权限', () => editGrant(d, change));
        button(actions, '撤销', () => {
            if (confirm('撤销「' + name + '」的配对？再次连接需要重新确认。已受理的操作可能继续完成。')) {
                act('revoke', {id: d.id});
            }
        }, 'ml-text ml-danger');
        tag(row, 'p', '', 'ml-last');
        if (d.last) {
            const r = d.last;
            tag(row, 'p', '图片回传 ' + r.width + ' × ' + r.height + ' · ' + r.bytes.toLocaleString() +
                ' 字节 · 编号 ' + r.id.slice(0, 8) + ' · SHA-256 ' + r.sha256.slice(0, 12) + '…');
        }
    }
    function devices(s) {
        const pending = JSON.stringify(s.pending);
        if (pendingKey !== pending) {
            pendingKey = pending;
            el('Requests').hidden = !s.pending.length;
            el('Pending').replaceChildren();
            s.pending.forEach(d => renderDevice(el('Pending'), d, true));
        }
        // A phone heartbeat should not steal keyboard focus or reset an unsaved permission choice.
        const key = JSON.stringify(s.devices, (k, v) => (k === 'lastSeen' || k === 'route') ? undefined : v);
        if (deviceKey !== key) {
            deviceKey = key;
            el('Devices').replaceChildren();
            el('Count').textContent = s.devices.length + ' 台';
            el('Empty').hidden = !!s.devices.length;
            s.devices.forEach(d => renderDevice(el('Devices'), d, false));
            if (editing && !s.devices.some(d => editing.id === d.id && editing.scope === d.scope)) closeGrant();
        }
        s.devices.forEach((d, i) => {
            const date = new Date(d.lastSeen * 1000).toLocaleString('zh-CN', {hour12: false});
            const route = routes[d.route] ? ' · ' + routes[d.route] : '';
            const line = el('Devices').children[i].querySelector('.ml-last');
            const text = '最近连接 ' + date + route;
            if (line.textContent !== text) line.textContent = text;
        });
    }
    function closeViewer() {
        if (el('Viewer').open) {
            window.MathBankModal.close(el('Viewer'));
            el('Viewer').close();
        }
        el('LargeQR').removeAttribute('src');
    }
    el('Zoom').onclick = () => {
        if (el('QR').hidden) return;
        el('LargeQR').src = el('QR').src;
        el('Viewer').showModal();
        window.MathBankModal.open(el('Viewer'), {onEscape: closeViewer, initialFocus: el('ZoomClose')});
    };
    el('ZoomClose').onclick = closeViewer;
    el('Viewer').addEventListener('cancel', event => { event.preventDefault(); closeViewer(); });
    el('Viewer').onclick = event => { if (event.target === el('Viewer')) closeViewer(); };

    function clearPairing() {
        closeViewer();
        el('Zoom').hidden = true;
        el('QR').hidden = true;
        el('QR').removeAttribute('src');
        el('Login').hidden = true;
        el('Login').removeAttribute('href');
        el('Address').textContent = '';
    }
    function clearState() {
        closeGrant();
        clearPairing();
        el('Active').hidden = true;
        el('Devices').replaceChildren();
        el('Pending').replaceChildren();
        el('Network').replaceChildren();
        networkKey = deviceKey = pendingKey = '';
    }
    function connection(s) {
        const local = s.mode === 'lan', ready = s.phase === 'ready';
        const select = el('Network');
        const key = JSON.stringify([s.choices, local && s.address]);
        if (networkKey !== key) {
            networkKey = key;
            const preferred = local && s.address ? s.address.split(':')[0] : select.value;
            select.replaceChildren();
            for (const item of s.choices) select.add(new Option(item.label + ' · ' + item.ip, item.ip));
            if (!s.choices.length) select.add(new Option('未找到活动网卡', ''));
            if (s.choices.some(item => item.ip === preferred)) select.value = preferred;
        }
        select.disabled = el('Lan').disabled = !s.choices.length;
        el('Lan').setAttribute('aria-pressed', String(local));
        el('Tail').setAttribute('aria-pressed', String(s.mode === 'tailscale'));
        el('Pause').hidden = s.mode === 'choose';
        el('Setup').hidden = ready;
        el('Pair').hidden = !ready;
        if (!ready) {
            clearPairing();
            const [status, step, hint] = phases[s.phase] || phases.starting;
            el('Status').textContent = status;
            el('Step').textContent = step;
            el('Hint').textContent = s.phase === 'choose' && !s.choices.length
                ? '没有找到可用的局域网地址。请接入 Wi-Fi 或有线网络，或使用跨网连接。' : hint;
            const action = {
                login: [s.login, '登录 Tailscale'],
                approval: ['https://login.tailscale.com/admin/machines', '检查设备审批'],
                dns: ['https://login.tailscale.com/admin/dns', '前往 DNS 设置'],
                'cert-error': ['https://login.tailscale.com/admin/dns', '检查 DNS 设置']
            }[s.phase];
            if (action && /^https:\/\/(login|controlplane)\.tailscale\.com\//.test(action[0])) {
                el('Login').href = action[0];
                el('Login').textContent = action[1];
                el('Login').hidden = false;
            }
            return;
        }
        el('Login').hidden = true;
        el('Login').removeAttribute('href');
        el('Status').textContent = local ? '局域网已开启' : '私网已连接';
        el('PairTitle').textContent = local ? '安卓扫码配对' : '跨网配对';
        el('PairHint').textContent = local
            ? '安卓打开 MathBank Link，选择「局域网」。二维码仅供一次申请，请勿转发。'
            : '安卓选「应用内连接」。iPhone 连接官方 Tailscale 后，用相机扫码，在 Safari 打开。';
        const seconds = Math.max(0, s.until - Math.floor(Date.now() / 1000));
        const open = seconds > 0;
        const src = open && s.qr ? 'data:image/png;base64,' + s.qr : '';
        el('Firewall').hidden = !local || !src;
        el('Zoom').hidden = el('QR').hidden = !src;
        if (!src || el('QR').getAttribute('src') !== src) {
            closeViewer();
            if (src) {
                el('QR').src = src;
                requestAnimationFrame(() => {
                    if (opened && !el('Zoom').hidden) el('Zoom').scrollIntoView({block: 'nearest'});
                });
            } else el('QR').removeAttribute('src');
        }
        el('Invite').textContent = open ? '停止新配对' : local ? '生成一次性二维码' : '允许新配对';
        el('Invite').classList.toggle('ml-primary', !open);
        el('Timer').textContent = !open ? '有效期 5 分钟' : s.scanned ? '已扫码，请核对设备' :
            '剩余 ' + Math.floor(seconds / 60) + ' 分 ' + String(seconds % 60).padStart(2, '0') + ' 秒';
        el('Address').textContent = s.address;
        el('Copy').hidden = local;
    }
    function render(data) {
        if (current?.generation !== data.generation) clearState();
        current = data;
        const active = data.enabled;
        el('Active').hidden = !active;
        el('Intro').hidden = active;
        el('AutoLabel').hidden = !active && !data.autoStart;
        el('Auto').checked = !!data.autoStart;
        el('Toggle').textContent = active ? '关闭手机连接' : '开启手机连接';
        el('Toggle').classList.toggle('ml-primary', !active);
        el('Toggle').disabled = !active && ['unsupported', 'missingComponent', 'integrity'].includes(data.issue);
        el('Status').classList.toggle('ml-online', data.state?.phase === 'ready');
        el('Summary').textContent = active
            ? '用手机查题、组卷或拍照录题。切换连接方式会断开原通道。'
            : '用手机查题、组卷或拍照录题。再次开启时沿用上次的连接方式和配对。';
        if (active) {
            connection(data.state);
            devices(data.state);
        } else {
            el('Status').textContent = data.issue === 'occupied' ? '连接由其他程序管理' : data.issue ? '未能开启' : '已关闭';
        }
    }
    async function request(action, options = {}) {
        clearTimeout(timer);
        const id = ++serial;
        const changing = action !== 'status';
        if (changing) {
            busy = true;
            panel.setAttribute('aria-busy', 'true');
            warn();
            notice(action === 'start' ? '正在开启手机连接…' : action === 'stop' ? '正在关闭手机连接…' : '');
        }
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 22000);
        let retry = false;
        try {
            const response = await fetch('/api/settings/mobile-link', {
                method: 'POST', cache: 'no-store', redirect: 'error', signal: controller.signal,
                headers: {'Content-Type': 'application/json', 'X-MathBank-Launch-ID': window.__serverInstanceId || ''},
                body: JSON.stringify({action, generation: current?.generation || '', ...options})
            });
            const data = await response.json();
            if (!opened || id !== serial) return;
            if (!response.ok) {
                warn(messages[data.issue] || (response.status === 403 ? messages.local : messages.lost));
                notice();
                retry = response.status === 409;
                if (response.status !== 409) {
                    clearState();
                    current = null;
                    el('Toggle').disabled = true;
                    el('Status').textContent = '无法管理';
                }
                return;
            }
            if (changing || !data.enabled || data.issue || el('Alert').textContent === messages.lost) {
                warn(data.issue ? messages[data.issue] || messages.lost : '');
            }
            if (changing && !data.issue && ['grant', 'revoke'].includes(action)) closeGrant(true);
            render(data);
            if (changing) {
                notice(data.issue ? '' : ({
                    allow: '已配对，当前仅可演示。点击「题库权限」允许查题或组卷。',
                    deny: '已拒绝申请。', revoke: '已撤销配对。', grant: '已保存权限。手机可点「测速」刷新。',
                    auto: data.autoStart ? '下次启动这份题库时会自动开启手机连接。' : '已取消自动开启。',
                    stop: '手机连接已关闭。原有配对和权限已保留。'
                })[action] || '');
            }
        } catch (error) {
            if (id !== serial || !opened) return;
            warn(messages.lost);
            notice();
            clearState();
            current = null;
            el('Toggle').disabled = true;
            el('Status').textContent = '暂时不可用';
            retry = true;
        } finally {
            clearTimeout(timeout);
            if (opened && id === serial) {
                panel.removeAttribute('aria-busy');
                busy = false;
                if (current?.enabled || retry) {
                    timer = setTimeout(() => request('status'), changing ? 250 : retry ? 3000 : 1250);
                }
            }
        }
    }
    function act(action, options) {
        if (!opened || busy || !current) return;
        request(action, options);
    }
    function mode(name) {
        const s = current?.state;
        if (!s || busy) return;
        if (s.mode === name && s.phase === 'ready' &&
                (name !== 'lan' || el('Network').value === s.address.split(':')[0])) {
            if (!s.until) act('open');
            return;
        }
        if (s.mode !== 'choose' && s.phase === 'ready' &&
            !confirm('当前手机连接将中断，配对和权限会保留。继续吗？')) return;
        act('mode', name === 'lan' ? {mode: name, ip: el('Network').value} : {mode: name});
    }
    el('Toggle').onclick = () => {
        if (!current || busy) return;
        if (!current.enabled) act('start');
        else if (confirm('关闭手机连接？' + (current.autoStart ? '同时取消随题库自动开启。' : '') +
            '配对和权限会保留，已受理的操作可能继续完成。')) act('stop');
    };
    el('Auto').onchange = () => {
        const enabled = el('Auto').checked;
        el('Auto').checked = !!current?.autoStart;
        act('auto', {enabled});
    };
    el('Lan').onclick = () => mode('lan');
    el('Tail').onclick = () => mode('tailscale');
    el('Pause').onclick = () => mode('choose');
    el('Invite').onclick = () => act(current?.state?.until ? 'close' : 'open');
    el('Copy').onclick = async () => {
        const value = current?.state?.address;
        if (!value || current.state.mode !== 'tailscale') return;
        try {
            await navigator.clipboard.writeText(value);
            notice('私网地址已复制。');
        } catch { notice('请手动选择并复制私网地址。'); }
    };
    el('Scope').onchange = () => { el('ScopeHelp').textContent = scopes[el('Scope').value]; };
    el('Save').onclick = () => {
        if (editing) act('grant', {id: editing.id, scope: el('Scope').value});
    };
    el('Cancel').onclick = () => closeGrant(true);

    function close() {
        ++serial;
        clearTimeout(timer);
        opened = busy = false;
        current = null;
        panel.removeAttribute('aria-busy');
        clearState();
        notice();
        warn();
    }
    function open() {
        close();
        opened = true;
        el('Intro').hidden = false;
        el('Toggle').disabled = true;
        el('AutoLabel').hidden = true;
        el('Status').textContent = '正在检查';
        request('status');
    }
    window.MathBankMobileLink = {open, close};
})();
