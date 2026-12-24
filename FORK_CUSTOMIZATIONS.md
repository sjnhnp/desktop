# Fork Customizations & Upstream Merge Guide (`sjnhnp/desktop`)

本文件記錄了本 Fork 倉庫（`sjnhnp/desktop`）相對於上游 `zen-browser/desktop` 的所有自訂改動、設計意圖與合併規則，專門用於指導開發者或 AI Agent 在執行 **合併上游（Upstream Merge）** 時做出正確的衝突決策，確保**同時吸收上游新功能／Firefox 同步，並完整保留本倉庫的發佈流程、簽名與安全修復**。

---

## 一、給 AI / 開發者的上游合併工作流

```bash
# 1. 確保已設定上游 remote（只需執行一次）
git remote add upstream https://github.com/zen-browser/desktop.git 2>/dev/null || true

# 2. 拉取上游最新 dev 分支
git fetch upstream dev

# 3. 嘗試合併（不自動提交，方便逐項檢查衝突）
git merge --no-commit --no-ff upstream/dev
```

### 衝突決策三大原則

1. **Tier 1（Fork 專屬永久自訂）— 永遠保留本 Fork 邏輯**
   - 簽名公鑰、倉庫名稱、標準 GitHub Runner、手動觸發發佈、自動遞增版本號、零保留附件清理、Fork 隔離判斷，**絕不可**被上游覆蓋。
   - 若上游對 `.github/workflows/*.yml` 有新功能（例如新平台依賴、新 Firefox 編譯參數、新 toolchain），應**將上游的編譯步驟增量合併進來，但保留下方列出的全部 Fork 規則**。
2. **Tier 2（安全／Bug／效能修復）— 智慧比對後決定**
   - 衝突時先檢查上游新版本是否已經修復了同一個問題：
     - **若上游已修復（或重構移除了相關程式碼）**：採用上游版本即可，並從本文件對應條目移除或標註已合入上游。
     - **若上游仍存在該問題**：保留本 Fork 的修復（必要時適配上遊的新函式簽名或重構結構）。
3. **`surfer.json` 特別規則 — 雙邊欄位分開合併**
   - `version`（`product` / `version` / `candidate` / `candidateBuild`）：**採用上游**（同步最新 Firefox 版本）。
   - `brands.release.release.github.repo`、`brands.twilight.release.github.repo`：**保留本 Fork**（`"sjnhnp/desktop"`）。
   - `updateHostname`：**保留本 Fork**（`"sjnhnp.github.io/desktop"`）。
   - `brands.*.release.displayVersion`：取本 Fork 與上游中較高的版本號（後續 CI 留空觸發也會自動比對 `git tag` 遞增）。

---

## 二、Tier 1：Fork 專屬永久自訂（合併時必須保留）

### 1. MAR 簽名公鑰與 GitHub Settings
- **`build/signing/public_key.der`**：
  - **規則：永遠 `git checkout --ours build/signing/public_key.der`！**
  - 本檔案是 `sjnhnp/desktop` 專屬的 4096-bit RSA 自簽 MAR 憑證公鑰（`CN=MAR Signing`，`2000-01-01`–`9999-12-31`，SHA-256 指紋：`68:E7:E6:3F:5C:03:B0:76:10:BF:9C:1F:4B:52:CE:C9:26:ED:63:AF:F3:B4:B9:A8:51:87:12:90:D5:71:6D:27`）。
  - 對應私鑰與密碼已加密儲存在 GitHub Actions Secrets：
    - `ZEN_SIGNING_CERT_PEM_BASE64`
    - `ZEN_SIGNING_PRIVATE_KEY_PEM_BASE64`
    - `ZEN_MAR_SIGNING_PASSWORD`
  - 若不慎被上游公鑰覆蓋，CI 的 `mar_verify.sh` 會簽名驗證失敗，且編譯出的更新器將無法信任本 Fork 發佈的 `.mar` 更新檔。
- **GitHub Actions 權限**：Repository Settings -> Actions -> Workflow permissions 需維持 `Read and write permissions`。

### 2. 倉庫標識、自動更新與建置設定
- **`surfer.json`**：
  - `brands.release.release.github.repo` = `"sjnhnp/desktop"`
  - `brands.twilight.release.github.repo` = `"sjnhnp/desktop"`
  - `updateHostname` = `"sjnhnp.github.io/desktop"`（由本倉庫獨立的 `updates` 分支 + GitHub Pages 託管 `updates/browser/<target>/<channel>/update.xml`，指向本倉庫的 GitHub Releases `.mar` 檔案）
- **`src/build/moz-build.patch`**：
  - 將 `appini_defines["MOZ_APPUPDATE_HOST"]` 的預設值由 `"updates.zen-browser.app"` 改為 `"sjnhnp.github.io/desktop"`（因 Firefox 162 的 `moz.configure` 未暴露 `MOZ_APPUPDATE_HOST`，`CONFIG["MOZ_APPUPDATE_HOST"]` 在 `build/moz.build` 中恆為空，否則最終 `application.ini` 會回退指向官方 `updates.zen-browser.app`）。
- **`scripts/patch_fork_branding.py`** & **`package.json`（`postimport`）**：
  - 每次 `npm run import`（`surfer import` 之後）自動將 `engine/browser/branding/*/pref/firefox-branding.js` 中被 `surfer` 硬寫死的 `zen-browser.app` 更新／下載／發行說明連結覆寫回 `https://github.com/sjnhnp/desktop/releases...`（因 Firefox `pref_ReadDefaultPrefs` 以**反字母順序**載入 `defaults/preferences/*.js`，`firefox-branding.js` 的 `-` 會蓋過 `firefox.js` / `zen.js` 的 `.`！），並同步將 `engine/build/application.ini.in` 與 `engine/build/moz.build` 內的更新主機鎖定為 `surfer.json` 的 `updateHostname`（`sjnhnp.github.io/desktop`），同時校驗無殘留官方更新網域。
  - 注意：使用 npm `postimport` hook 而非串在 `import` 末尾，以確保 `npm run import -- --verbose` 的 `--verbose` 只傳給 `surfer import`。
- **`prefs/zen/updates.yaml`**：
  - 覆寫 `app.update.url.manual`（`https://github.com/sjnhnp/desktop/releases/latest`）、`app.update.url.details`、`app.releaseNotesURL.aboutDialog`、`app.releaseNotesURL.prompt`（與 `patch_fork_branding.py` 互為雙保險）。
- **`configs/common/mozconfig`**（及各平台 `mozconfig`）：
  - `export MOZ_SOURCE_REPO=${MOZ_SOURCE_REPO:-https://github.com/sjnhnp/desktop}`
  - 僅在偵測到 `sccache` 執行檔確實存在時才設定 `RUSTC_WRAPPER`（避免無 `sccache` 時 Rust 編譯失敗）。
  - 移除 `--enable-clang-plugin` 與 `MOZ_PACKAGE_JSSHELL=1`（減少免費 4 核 Runner 上無關瀏覽器執行效能的靜態分析／JS Shell 編譯耗時），並確保 `configs/{linux,windows,macos}/mozconfig` 均尊重 `ZEN_DISABLE_LTO=1`。
- **`scripts/fetch_macos_sdk.py`**：
  - 內建純 Python（僅用標準庫）XAR -> PBZX/Gzip -> CPIO（`070707`/`070701`/`070702`）跨平台解包與直接封裝 `.tar.gz` 功能，無需 `pkgutil` / macOS Runner，可直接於 `ubuntu-24.04` 上高速從健康 Apple CDN 節點下載並驗證 SHA-512（繞過 GitHub MacStadium macOS Runner 命中 `17.253.5.x` 殘缺節點在 16 MiB 處中斷的問題），並支援直接下載失敗時自動回退 4 MiB 分塊 HTTPS `Range`。

### 3. GitHub Actions 手動編譯、直接發佈與零保留附件
涵蓋檔案：
- `.github/workflows/build.yml`
- `.github/workflows/windows-release-build.yml`
- `.github/workflows/windows-profile-build.yml`
- `.github/workflows/linux-release-build.yml`
- `.github/workflows/macos-release-build.yml`
- `.github/workflows/macos-universal-release-build.yml`
- `.github/workflows/twilight-release-schedule.yml`
- `.github/workflows/sync-upstream.yml`
- `.github/workflows/issue-labeler.yml`
- `.github/workflows/clear-all-cache.yml`
- `.github/workflows/check-candidate-release.yml`
- `.github/workflows/src/release-build.sh`
- `.github/workflows/src/generate_release_notes.sh`
- `scripts/mar_sign.sh` & `scripts/mar_verify.sh` & `scripts/ensure_signmar.sh`
- `scripts/toolchain_release_cache.sh`

**合併時必須保留的 12 條 CI 規則：**
1. **標準 GitHub Runner 與官方 Actions**：所有 `blacksmith-*-ubuntu-2404` 必須維持 `ubuntu-24.04`；所有 `useblacksmith/setup-node@v5` 維持 `actions/setup-node@v4`；所有 `useblacksmith/cache@v5` 維持 `actions/cache@v4`。
2. **Token 回退**：同倉庫 Checkout / Release / PR / Issue 操作必須使用 `${{ secrets.DEPLOY_KEY || github.token }}`（或 `secrets.GITHUB_TOKEN`），不可假設 `DEPLOY_KEY` 一定存在。
3. **手動觸發、主力架構預設、LTO 開關與版本自動遞增（`build.yml`）**：
   - 保留 `workflow_dispatch` 輸入：`version`（預設 `""`，留空自動遞增）、`platforms`（預設 `windows-x64-macos`，並提供 `windows-x64`/`macos`/`all`/`windows`/`windows-linux`/`linux`；搭配 `windows-release-build.yml` 的 `arches` 矩陣輸入按需跳過 Windows ARM64）、`create_release`（預設 `true`）、`update_version`（預設 `true`）、`disable-pgo`（預設 `true`）、`disable-lto`（預設 `true`，免費 Runner 顯著提速）。
   - 保留 `build-data` 中的 Node.js 版本自動遞增腳本（不要退回壞掉的 `surfer ci --bump prerelease`），並透過 `npm run --silent surfer`（移除 `npm i -g @zen-browser/surfer`）。
   - `buildid` 維持 24 小時制 UTC：`date -u +"%Y%m%d%H%M%S"`（不可退回 12 小時制 `%I`）。
4. **直接發佈且零保留附件（失敗可續跑）**：
   - 跨 Job 暫存 Artifact 全部使用 `retention-days: 1`，且不上傳多餘的 `signed-mar-files` / `windows-x64-obj-*`（非上游倉庫）。
   - 保留結尾的 `cleanup-artifacts` Job（`if: ${{ needs.release.result == 'success' }}`，`permissions: actions: write`）：發佈成功時立即刪除該次 Run 的所有暫存 Artifacts；失敗時保留 24 小時（由 `retention-days: 1` 自動回收）以便直接 `Re-run failed jobs` 救回前面數小時的編譯產物。
5. **上游專用倉庫隔離**：所有操作 `zen-browser/updates-server`、`zen-browser/windows-binaries`、`zen-browser/release-utils`、`zen-browser/flatpak`、`flathub/app.zen_browser.zen` 與上游 release notes 的步驟／Job 必須保留 `if: ${{ github.repository == 'zen-browser/desktop' }}` 閘門，且 `updates-server` 推送必須在 GitHub Release 之後。
6. **Windows 免外接簽名機直接打包發佈**：在非 `zen-browser/desktop` 倉庫中，`windows-release-build.yml` 於 `release` 與 `twilight` 皆直接產出並暫存 `zen.installer*.exe`、`zen.win-*.zip`、`windows*.mar` 與 manifest 供 `release` Job 簽署 MAR 並直接發佈。
7. **macOS 無 Apple 憑證自動降級 ad-hoc 簽章與加速**：`macos-universal-release-build.yml` 僅在 `secrets.macOS_CERTIFICATES_P12_For_App_BASE64 != ''` 時執行 Developer ID 簽章與 Notarization；未配置時自動改用 `codesign --force --deep --sign -`，且保留 `HOMEBREW_NO_AUTO_UPDATE=1` / `HOMEBREW_NO_INSTALL_CLEANUP=1`、`$(brew --prefix gnu-tar)/libexec/gnubin` 寫入 `$GITHUB_PATH` 與 `if: always()` 憑證檔清理。
8. **單平台／跳過 Linux 時的 MAR 簽章與驗證**：保留 `release` Job 安裝 `libnss3-tools` 與呼叫 `scripts/ensure_signmar.sh`（跳過 Linux 編譯時自動從 `toolchains-cache` 還原或 3 秒獨立編譯 `signmar` 並快取），`mar_sign.sh` 使用 `certutil -N --empty-password` + `pk12util -w "$p12_password_file" -K ""`（避免無互動 TTY 的 CI 下 `signmar` 因 NSS DB 設密觸發 `QUIET_FGETS failed`），以及 `mar_sign.sh` / `mar_verify.sh` 對 `ZEN_ALLOW_PARTIAL_PLATFORMS=true` 的支援。
9. **Twilight Tag 對齊**：Twilight Release 使用 `tag_name: "twilight"`（與 `surfer` 生成的 `update.xml` URL 一致）。
10. **CI 安全防護**：禁止在 `run:` 中直接插值 `${{ inputs.* }}` / `${{ secrets.* }}`（全部透過 `env:` 傳遞），禁止 `set -x` 暴露 API Key／憑證密碼，並保留 `EXIT` trap 清理 `~/.zen-keys` 與簽名私鑰暫存檔。
11. **永久交叉編譯工具鏈快取（`toolchains-cache` Pre-release）**：`windows-release-build.yml` 的 `win-cross`、`macos-release-build.yml` 的 `mac-cross` 與 `mac-sdk-firefox-<ver>.tar.gz` 均透過 `toolchains-cache` GitHub Pre-release 永久快取；其中 `mac-sdk` 改跑在 **`ubuntu-24.04`** 並以純 Python `scripts/fetch_macos_sdk.py` 直接產出 `MacOSX.sdk.tar.gz`（徹底避開 MacStadium 殘缺 Apple CDN 節點與 macOS Runner 排隊），`macos-universal-release-build.yml` 維持 `macos-15` 並直接復用 `macos-sdk` artifact；合併上游時切勿退回 `actions/cache` / `useblacksmith/cache` 或 `macos-26` 單點排隊。
12. **Fork 自動更新清單元發布（`updates` 分支 + GitHub Pages）**：`build.yml` 的 `release` Job 在 GitHub Release 發布完成且 MAR 簽章校驗通過後，會自動將 `update.xml` 複製提交至本倉庫的 `updates` 分支，透過 GitHub Pages（`https://sjnhnp.github.io/desktop/updates/browser/.../update.xml`）提供用戶端自動熱更新；合併上游時必須保留此步驟。

---

## 三、Tier 2：安全、穩定性、效能與腳本修復清單

合併上游時，若下列檔案產生衝突，請對照此清單確認**上游是否已修復同一問題**；若上游尚未修復，請保留本 Fork 的修補：

### 1. 安全強化（Security）
- `src/zen/mods/ZenMods.mjs`、`src/zen/mods/actors/ZenModsMarketplaceParent.sys.mjs`：
  - 新增 `isValidModId()` 防止 `modId` 路徑穿越／清空整個 `zen-themes` 目錄／原型鍵污染，並檢查 `requestMod` 回傳 `null`。
  - `#downloadUrlToFile` 檢查 `fetch()` 重新導向後的 `response.url` 協定必須仍為 `https:`。
  - `#readStylesheet()` 修正改為檢查 `#styleSheetPath` 而非目錄 `modsRootPath`。
- `src/zen/boosts/actors/ZenBoostsParent.sys.mjs`（**已合入上游**，上游 `gh-17512` 附近提交已改用 `#boostDomain` 與 `gZenBoostsManager.isSafeSelector()` 並新增測試 `browser_boosts_sender_domain.js`）。
- `src/zen/common/actors/ZenContentHandlerParent.sys.mjs`：
  - `OpenGlance` 使用 `#linkData(message.data)` 白名單過濾；`RecordLinkClickData` 僅接受有限數值並限制 `width`/`height` 上限。
- `src/zen/library/ZenLibraryWidget.sys.mjs`：
  - 下載來源連結改用 `openWebLinkIn`（取代 `openTrustedLinkIn`）；補上 `destroy()` 移除 `#button` 監聽器與 `#openDownload` 空值保護。
- `src/zen/integrations/ZenIntegration.sys.mjs`、`src/zen/integrations/providers/ZenGoogleCalendarAgenda.sys.mjs`（`ZenIntegrationsUI.sys.mjs` 與 `meetUrl` 的 `isWebUrl`／`openLinkIn` 安全校驗已合入上游）：
  - 外部連結／`htmlLink` 僅允許 `http:`/`https:`；修正日曆事件缺少 `start`/`end` 導致整批同步失敗，並保留 `at()` 空值防護。
- `src/zen/live-folders/ZenLiveFoldersManager.sys.mjs`、`src/zen/live-folders/providers/GithubLiveFolder.sys.mjs`、`src/zen/live-folders/ZenLiveFoldersUI.sys.mjs`：
  - `addTrustedTab` 前強制檢查 `http:`/`https:`；修正 `GithubLiveFolder` 用 `getAttribute("href")` 並轉 `.href` 字串；補上 `liveFolder` / `tabsState` 空值防護。
- `tools/virustotal-checker/src/scanner.cc`：
  - 過濾檔名中 `\r`/`\n`/`"` 防止 HTTP Header 注入；補上 `curl_easy_init` 空值檢查與 `curl_slist_free_all`/`curl_easy_cleanup` 釋放。

### 2. 核心穩定性、資料遺失與記憶體外洩（Bugs & Leaks）
- `src/zen/sessionstore/ZenSessionManager.sys.mjs`：`#collectUsedTabsFromWindows` 改以 `tabData.zenSyncId || tabData` 為 key，避免無 `zenSyncId` 的分頁全部碰撞在 `undefined` 而靜默遺失。
- `src/zen/sessionstore/ZenWindowSync.sys.mjs`：`#styleSwapedBrowsers` 與 `#captureBrowserToURL` 加入完整 `try/catch/finally` 防止 swap 佇列死鎖與 `ImageBitmap` 外洩；修正 `removeEssentials` 傳入 `!originalIsPinned`、`targetTab?._zenPinnedInitialState`、`window.closed || window._zenClosingWindow`、移除無效 `WeakMap.size`。
- `src/zen/common/modules/ZenUIManager.mjs`：`elementAnimate` 同時監聽 `onfinish` 與 `oncancel`，避免動畫取消造成 Promise 永久掛起。
- `src/zen/tabs/ZenPinnedTabManager.mjs`：`TabStateCache.update` 改傳 `tab.linkedBrowser.permanentKey`；修正 `onCloseTabShortcut` 迴圈提早 `return`、`targetTab === gBrowser.tabs.at(-1)`、`_setResetPinSublabel` 與 `#isPinnedUrl` 防護、以及 `_clearAccelKeyListener` 清理。
- `src/zen/spaces/ZenSpaceManager.mjs`：修正 `switchTabIfNeeded` 在 `containerSpecificEssentials` 下的誤判、`contextChangeContainerTab` `NaN`/鎖死防護、wheel 監聽器改 `{ passive: false }`、3 處無效屬性名稱修正（`this.activeWorkspace`、`new CustomEvent(..., { bubbles: true })`、`this.activeWorkspaceIndicator`），以及 `#performWorkspaceChange`/`getDefaultContainer` 空值防護。
- `src/zen/spaces/ZenGradientGenerator.mjs`：修正 `calculateCompliments` 先空值檢查、`calculateInitialPosition` 移除多餘 `/ 100`、`onWorkspaceChange` 使用 `browser.document` 與 `browser.gZenThemePicker.currentTexture`、`updateCurrentWorkspace` 空色值防護，以及 `uninitThemePicker` 清理材質拖曳監聽器。
- `src/zen/spaces/ZenSpace.mjs`、`src/zen/spaces/ZenSpaceIcons.mjs`：`disconnectedCallback` 呼叫 `#unwatchNewTabPasteModifier()`；拖曳前先清理未完成的上一次拖曳監聽器。
- `src/zen/drag-and-drop/ZenDragAndDrop.js`：修正非分頁拖放 `#handle_dropSwitchSpace` 空值崩潰、`mozItemCount` 檢查、`handle_dragend` 空值與正確的 `ownerGlobal.removeEventListener`、`screenY` 筆誤、50ms `updateDragImage` 保護。
- `src/zen/folders/ZenFolders.mjs`：修正 `animateUnload` 括號優先權、移除過濾 `popuphidden` 上的 `{ once: true }` 防止洩漏全域 `keydown` 監聽器、修正 `changeFolderToSpace` 清理 `oldWorkspaceId`。
- `src/zen/glance/ZenGlanceManager.mjs`：修正 `quickCloseGlance` 空指標、關閉最後分頁／無 parent 鎖死狀態、`!this.#currentParentTab.selected`、`#animateGlanceOpening` 錯誤恢復與 `ImageBitmap` 釋放。
- `src/zen/split-view/ZenViewSplitter.mjs`：修正 `restoreDataFromSessionStore` 誤用 `return` 與 `groupData.gridType`、`_removeNodeSplitters` 遞迴傳遞 `recursive`、`setTabsDocShellState` 選中分頁清理監聽器、`disableTabRearrangeView` 移除 `dragend` 與空值保護、`onLocationChange` 空值保護、拖曳分割 `mozItemCount` 與 `originalArgs` 檢查。
- `src/zen/urlbar/ZenUBGlobalActions.sys.mjs`、`src/zen/urlbar/ZenUBSidebarProvider.sys.mjs`、`src/zen/urlbar/ZenUrlbarController.mjs`：修正「重新開啟已關閉分頁」可用判斷（`> 0`）、側邊欄資料夾路徑加 `seen` Set 防環狀死迴圈、無條件重置 `#lastTab = null`。
- `src/zen/library/sections/ZenLibraryHistorySection.mjs`、`src/zen/library/ZenLibraryUtils.sys.mjs`、`src/zen/library/ZenLibrary.mjs`：支援陣列版 `#withoutClosedId`、`joinDownloadStatus` 空陣列保護、`disconnectedCallback`/`#teardown` 安全移除 observer。
- `src/zen/browser-toolbar/ZenBrowserToolbar.sys.mjs`、`src/zen/browser-toolbar/ZenPortraitCapture.sys.mjs`：修正 `removeProgressListener`、`#showCallout` 偵測斷開連線分頁、`#copy` 用 `try/finally` 釋放 `#snapshot`。
- `src/zen/common/sys/ui/ZenUIComponent.sys.mjs`、`src/zen/common/sys/ui/ZenProgressBar.sys.mjs`、`src/zen/media/ZenMediaController.sys.mjs`：`unload` 自動移除進度監聽器、補上 `ZenProgressBar.uninit()` 與分頁切換重掛、MediaController 補上 `?.` 防護／引用 CSS `url()`／走 `this.addEventListener`。
- `src/zen/boosts/ZenBoostsEditor.mjs`、`src/zen/boosts/ZenZapDissolve.sys.mjs`、`src/zen/boosts/ZenSelectorComponent.sys.mjs`：修復 `updateArcFill` 無限遞迴、WebGL/零尺寸元素回呼與不鎖死、更新迴圈內 `tempBuild` 並檢查父節點為元素。
- `src/zen/downloads/ZenDownloadAnimation.mjs`、`src/zen/share/ZenShareManager.mjs`、`src/zen/share/ZenShareClient.sys.mjs`、`src/zen/common/modules/ZenToasts.mjs`、`src/zen/compact-mode/ZenCompactMode.mjs`、`src/zen/common/modules/ZenVerticalTabsManager.mjs`、`src/zen/common/sys/ZenCustomizableUI.sys.mjs`：修復 `** 2` 筆誤、分享預覽類型驗證與 `#cachePromise` 競態、重用 Toast 移除舊按鈕、`pointerEvents`/`pointer-events` 筆誤、`gZenCompactModeManager.preference`/`"max-width"`、Live `HTMLCollection` 轉陣列。
- **原生 C++ / Objective-C++ / Rust**：
  - `src/zen/toolkit/common/cocoa/ZenShareInternal.mm`、`ZenPreviousApplication.mm`：MRR 記憶體外洩與 `nil` 通知防護。
  - `src/zen/boosts/nsZenBoostsStyle.cpp`、`nsZenBoostsColorFilter.cpp`：非負色相角與正規化、防止 `255 - channelFloor` 無號下溢。
  - `tools/ffprefs/src/main.rs`、`prefs/zen/zen.yaml`：`@cond` 保留 `third_arg`（`sticky`/`locked`）、排序設定檔順序、移除重複 `zen.haptic-feedback.enabled`。

### 3. 效能優化與維運腳本（Performance & Scripts）
- `src/zen/common/emojis/ZenEmojiPicker.mjs`：表情搜尋由 $O(N^2)$ 改為 $O(N)$ `Map` 查詢，並加上 `#anchor?.parentElement?.` 防護。
- `src/zen/space-routing/ZenSpaceRoutingManager.sys.mjs`：`routeUri()` 直接讀取內部 `routes` 避免每次導航 `structuredClone`，補齊 `#file?.data` 檢查。
- `scripts/download-language-packs.sh`：移除 `rm -rf ~/tools` 與全域 `git config`，改用 `--depth 1` 單 commit fetch。
- `scripts/download_pgo_extended_corpus.py`：`tar.extractall(..., filter="data")` + `timeout=120`。
- `scripts/check_rc_response.py`、`scripts/discord_notify.py`、`scripts/update_ff.py`、`scripts/update_external_patches.py`、`scripts/recalculate-patches.sh`、`scripts/remove-failed-jobs.sh`、`build/windows/sign.ps1`：支援 `_BUILD2+`、Discord `User-Agent`、`git ls-remote` 取代整庫 clone、UTF-8 編碼、RFC 3161 SHA-256 時間戳記與錯誤碼檢查。

---

## 四、合併後檢查清單（Post-Merge Verification）

每次合併上游完成、準備推送前，請務必逐項確認：

- [ ] `build/signing/public_key.der` 的 SHA-256 指紋仍為 `68:E7:E6:3F:...`（未被上游憑證覆蓋）：
  ```bash
  openssl x509 -in build/signing/public_key.der -inform DER -noout -fingerprint -sha256
  ```
- [ ] `surfer.json` 中 `brands.release.release.github.repo` 與 `brands.twilight.release.github.repo` 均為 `"sjnhnp/desktop"`，且 `updateHostname` 為 `"sjnhnp.github.io/desktop"`。
- [ ] `.github/workflows/*.yml` 中**不存在** `blacksmith-` 或 `useblacksmith/`：
  ```bash
  git grep -i "blacksmith" .github/workflows/
  ```
- [ ] `.github/workflows/build.yml` 仍保留：
  - `version`（留空自動遞增）與 `platforms` 手動觸發輸入
  - `disable-pgo` 預設 `true`、`create_release` 預設 `true`
  - `cleanup-artifacts` Job（`if: ${{ needs.release.result == 'success' }}`）：成功發佈即刪除所有暫存附件，失敗保留 24h 以便續跑
  - `zen-browser/*` 與 `flathub/*` 步驟皆受 `github.repository == 'zen-browser/desktop'` 保護
- [ ] `scripts/mar_sign.sh` 與 `scripts/mar_verify.sh` 保留 `ZEN_ALLOW_PARTIAL_PLATFORMS` 支援與安全 `umask 077` / `EXIT` trap。
- [ ] `prefs/zen/updates.yaml` 仍覆寫 `app.update.url.manual` 與 `app.update.url.details` 指向 `https://github.com/sjnhnp/desktop/releases`。
- [ ] `src/build/moz-build.patch` 仍將 `appini_defines["MOZ_APPUPDATE_HOST"]` 設為 `"sjnhnp.github.io/desktop"`（非 `"updates.zen-browser.app"`），且 `package.json` 保留 `"postimport": "python3 scripts/patch_fork_branding.py"`。
- [ ] `windows-release-build.yml` 與 `macos-release-build.yml` 仍透過 `scripts/toolchain_release_cache.sh` 讀寫 `toolchains-cache` Pre-release（而非 `actions/cache`），且保留 `permissions: contents: write`。
