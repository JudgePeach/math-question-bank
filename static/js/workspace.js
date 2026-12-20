(function () {
    'use strict';

    const workspaceIds = ['dashboard', 'bank', 'import', 'paper', 'records', 'qa'];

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
        if (location) location.textContent = workspaceName;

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
            if (previousWorkspace === 'paper') window.closePaperFilterPopover?.(false);
            if (workspaceId === 'import') {
                const section = document.getElementById('importWorkspaceSection');
                if (section) section.dataset.returnNavTarget = previousWorkspace;
            }
        }

        updateNavigation(workspaceId, workspaceName);
        document.body.dataset.workspace = workspaceId;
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

    // Use the shared editor guard rather than leaving an unsaved edit behind.
    window.openBankLibrary = function () {
        if (typeof checkAndSwitch !== 'function') return;
        return checkAndSwitch(() => {
            window.selectWorkspace('bank', '题库管理');
            if (activeSidebarTab !== 'bank') switchSidebarTab('bank');
            document.querySelector('.bank-filter-toggle')?.focus({preventScroll: true});
        });
    };

    // Place the import center beside the other workspaces in the shared shell.
    const mainWorkspaceContainer = document.querySelector('#appContentShell > main');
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
