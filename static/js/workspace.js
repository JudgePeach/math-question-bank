(function () {
    'use strict';

    const workspaceIds = ['dashboard', 'bank', 'import', 'paper', 'records', 'qa'];
    const navigation = document.getElementById('appNavigation');
    const railToggle = document.getElementById('appNavRailToggle');
    const railStorageKey = 'mathbank_navigation_collapsed';
    const compactDesktop = window.matchMedia('(min-width: 769px) and (max-width: 1199px)');
    let railPreference = null;
    try {
        const saved = localStorage.getItem(railStorageKey);
        if (saved === 'true' || saved === 'false') railPreference = saved === 'true';
    } catch (error) {
        // Use the workspace default when browser storage is unavailable.
    }

    function updateRail(workspace) {
        if (!navigation || !railToggle) return;
        const collapsed = railPreference ?? compactDesktop.matches;
        navigation.dataset.collapsed = String(collapsed);
        railToggle.setAttribute('aria-expanded', String(!collapsed));
        const label = collapsed ? '展开主侧栏' : '收起主侧栏';
        railToggle.setAttribute('aria-label', label);
        railToggle.dataset.tooltip = label;
        const mode = railPreference === null ? 'auto' : railPreference ? 'collapsed' : 'expanded';
        for (const input of navigation.querySelectorAll('input[name="appRailMode"]')) input.checked = input.value === mode;
        navigation.querySelectorAll('.app-nav-item').forEach(button => {
            if (collapsed) button.dataset.tooltip = button.querySelector('span')?.textContent || '';
            else delete button.dataset.tooltip;
        });
    }

    function setRailPreference(value) {
        railPreference = value;
        try {
            if (value === null) localStorage.removeItem(railStorageKey);
            else localStorage.setItem(railStorageKey, String(value));
        } catch (error) {
            // The current page can still remember the choice.
        }
        updateRail(document.body.dataset.workspace);
    }
    const railOptions = document.getElementById('appRailOptions');
    const railPopover = document.getElementById('appRailPopover');
    function closeRailOptions(focus = false) {
        if (!railPopover || railPopover.hidden) return;
        railPopover.hidden = true;
        railOptions.setAttribute('aria-expanded', 'false');
        if (focus) railOptions.focus({preventScroll:true});
    }
    railToggle?.addEventListener('click', () => {
        closeRailOptions();
        setRailPreference(navigation.dataset.collapsed !== 'true');
    });
    railOptions?.addEventListener('click', () => {
        if (!railPopover.hidden) { closeRailOptions(true); return; }
        railPopover.hidden = false;
        railOptions.setAttribute('aria-expanded','true');
        railPopover.querySelector('input:checked')?.focus({preventScroll:true});
    });
    railPopover?.addEventListener('change', event => {
        if (event.target.name !== 'appRailMode') return;
        setRailPreference(event.target.value === 'auto' ? null : event.target.value === 'collapsed');
    });
    document.addEventListener('pointerdown', event => {
        if (!railOptions?.parentElement.contains(event.target)) closeRailOptions();
    });
    document.addEventListener('focusin', event => {
        if (!railOptions?.parentElement.contains(event.target)) closeRailOptions();
    });
    window.addEventListener('blur', () => closeRailOptions());
    railOptions?.parentElement.addEventListener('keydown', event => {
        if (event.key === 'Escape') { event.preventDefault(); closeRailOptions(true); }
    });
    const resizeRail = () => { closeRailOptions(); updateRail(document.body.dataset.workspace); };
    if (compactDesktop.addEventListener) compactDesktop.addEventListener('change', resizeRail);
    else compactDesktop.addListener(resizeRail);

    function bindHeaderDisclosure(prefix) {
        const container = document.getElementById(prefix + 'DropdownContainer');
        const trigger = document.getElementById(prefix + 'DropdownBtn');
        const options = document.getElementById(prefix + 'DropdownMenu');
        const arrow = document.getElementById(prefix + 'DropdownArrow');
        if (!container || !trigger || !options) return;

        function setOpen(open) {
            options.hidden = !open;
            trigger.setAttribute('aria-expanded', String(open));
            arrow?.classList.toggle('rotate-180', open);
        }

        function closeAndReturnFocus() {
            trigger.focus();
            setOpen(false);
        }

        trigger.addEventListener('click', () => setOpen(options.hidden));
        options.addEventListener('click', event => {
            if (event.target.closest('button')) closeAndReturnFocus();
        });
        container.addEventListener('keydown', event => {
            if (event.key === 'Escape' && !options.hidden) {
                event.preventDefault();
                closeAndReturnFocus();
            }
        });
        container.addEventListener('focusout', event => {
            if (event.relatedTarget && !container.contains(event.relatedTarget)) setOpen(false);
        });
        document.addEventListener('click', event => {
            if (!container.contains(event.target) && !options.hidden) {
                if (options.contains(document.activeElement)) closeAndReturnFocus();
                else setOpen(false);
            }
        });
    }

    bindHeaderDisclosure('workspace');
    bindHeaderDisclosure('theme');

    function updateNavigation(workspaceId, workspaceName) {
        document.querySelectorAll('[data-app-nav-target]').forEach(button => {
            if (button.dataset.appNavTarget === workspaceId) {
                button.setAttribute('aria-current', 'page');
            } else {
                button.removeAttribute('aria-current');
            }
        });
        const title = document.getElementById('currentWorkspaceName');
        if (title) title.textContent = workspaceName;
        const location = document.getElementById('appLocationName');
        if (location) location.textContent = document.querySelector('[data-app-nav-target="' + workspaceId + '"] > span')?.textContent || workspaceName;

        for (const id of workspaceIds) {
            document.getElementById(`ws-check-${id}`)?.classList.toggle('hidden', id !== workspaceId);
            const button = document.getElementById(`ws-btn-${id}`);
            button?.classList.toggle('font-medium', id === workspaceId);
            if (id === workspaceId) button?.setAttribute('aria-current', 'page');
            else button?.removeAttribute('aria-current');
        }
    }

    window.selectWorkspace = function (workspaceId, workspaceName) {
        if (workspaceId === 'qa' && window.__qaEnabled === false) return;

        document.documentElement.classList.remove('init-ws-dashboard', 'init-ws-paper');
        const previousWorkspace = document.body.dataset.workspace || 'dashboard';
        if (workspaceId !== previousWorkspace) {
            if (previousWorkspace === 'bank') window.closeBankFilterPopover?.(false);
            if (previousWorkspace === 'paper') {
                window.closePaperFilterPopover?.(false);
                window.suspendPaperLivePreview?.();
            }
            if (workspaceId === 'import') {
                const section = document.getElementById('importWorkspaceSection');
                if (section) section.dataset.returnNavTarget = previousWorkspace;
            }
        }

        updateNavigation(workspaceId, workspaceName);
        document.body.dataset.workspace = workspaceId;
        updateRail(workspaceId);
        try {
            localStorage.setItem('mathbank_active_workspace', workspaceId);
            if (window.__serverInstanceId) {
                localStorage.setItem('mathbank_server_instance_id', window.__serverInstanceId);
            }
        } catch (error) {
            // Navigation also works when the browser blocks local storage.
        }

        const target = workspaceIds.includes(workspaceId) ? workspaceId : 'bank';
        if (target === 'bank') window.closeBankDetail?.();
        for (const id of workspaceIds) {
            document.getElementById(`${id}WorkspaceSection`)?.classList.toggle('hidden', id !== target);
        }
        if (target === 'dashboard') window.loadDashboardData?.();
        if (target === 'paper') window.renderPaperWorkspace?.();
    };

    // Place the import center beside the other workspaces in the shared shell.
    const mainWorkspaceContainer = document.querySelector('#appContentShell > main');
    document.addEventListener('keydown', event => {
        if (event.defaultPrevented || event.isComposing || event.key !== '/' || event.metaKey || event.ctrlKey || event.altKey ||
            event.target?.closest?.('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]')) return;
        if ([...document.querySelectorAll('[role="dialog"],[aria-modal="true"],dialog[open]')].some(dialog => dialog.getClientRects().length)) return;
        const ids = {bank:'searchInput'};
        const field = document.getElementById(ids[document.body.dataset.workspace] || '');
        if (!field || field.disabled || !field.getClientRects().length) return;
        event.preventDefault();
        field.focus();
        field.select();
    });
    const importWorkspaceSection = document.getElementById('importWorkspaceSection');
    const paperWorkspaceSection = document.getElementById('paperWorkspaceSection');
    if (mainWorkspaceContainer && importWorkspaceSection && paperWorkspaceSection
        && importWorkspaceSection.parentElement !== mainWorkspaceContainer) {
        mainWorkspaceContainer.insertBefore(importWorkspaceSection, paperWorkspaceSection);
    }

    document.addEventListener('DOMContentLoaded', () => {
        // Reloading returns home. The feature scripts restore their own data.
        window.selectWorkspace('dashboard', '工作台');
    }, { once: true });
})();
