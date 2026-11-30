// Optional real-browser settings check against a disposable source-only server.
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE);

(async () => {
    const browser = await chromium.launch({ executablePath: process.env.MATHBANK_BROWSER_EXECUTABLE, headless: true });
    try {
        for (const width of [1366, 375]) {
            const page = await browser.newPage({ viewport: { width, height: 900 } });
            const errors = [];
            page.on('pageerror', error => errors.push(error.message));
            await page.goto(process.argv[2], { waitUntil: 'networkidle' });
            await page.evaluate(() => openSettingsModal());
            await page.waitForFunction(() => document.getElementById('settingsZhongzhanGptKey').value.includes('••••'));
            await page.selectOption('#settingsZhongzhanGptProtocol', 'responses');
            for (const task of ['solve', 'parse', 'classify', 'ocr', 'draw']) {
                await page.selectOption(`#${task}ModelProvider`, 'zhongzhan_gpt');
                await page.fill(`#settings_${task}_model_input`, 'custom');
                await page.selectOption(`#settings_${task}_reasoning_select`, 'high');
            }
            const input = page.locator('#settingsZhongzhanGptBaseUrl');
            assert.ok((await input.inputValue()).startsWith('http://127.0.0.1:'));
            await page.locator('#settingsZhongzhanGptKey').scrollIntoViewIfNeeded();
            const rect = await page.locator('#settingsZhongzhanGptKey').boundingBox();
            assert.ok(rect.width > 40 && rect.x >= 0 && rect.x + rect.width <= width);
            const saved = page.waitForResponse(response => response.url().endsWith('/api/settings/save'));
            await page.locator('#btnSettingsSave').click();
            const response = await saved;
            assert.equal(response.status(), 200);
            assert.equal((await response.json()).status, 'success');
            const settings = await page.evaluate(() => fetch('/api/settings').then(r => r.json()));
            for (const task of ['solve', 'parse', 'classify', 'draw']) {
                assert.equal(settings[`prefer_${task}_model`], 'ZHONGZHAN_GPT/custom:high');
            }
            assert.equal(settings.prefer_engine, 'zhongzhan_gpt');
            assert.equal(settings.zhongzhan_gpt_ocr_model, 'custom:high');
            assert.deepEqual(errors, []);
            await page.close();
        }
        console.log('Relay settings passed at desktop and 375px');
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
