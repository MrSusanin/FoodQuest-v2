# Food Quest v2

Трекер питания/здоровья + квиз (476 вопросов по терапии) + AI-чат (DeepSeek через OpenCode).

## Платформы
- Web (index.html + app.js)
- iOS (SwiftUI + WKWebView, сборка IPA через GitHub Actions)
- Desktop (Electron, Windows)

## Структура
- `Web/` — веб-приложение
- `ios/` — iOS-обёртка (submodule: food-quest-ios)
- `desktop/` — Electron
- `altinstall/` — автоматический sideload на iPhone (AltServer)

## Сборка
- iOS: GitHub Actions workflow `Build Food Quest IPA`
- Desktop: GitHub Actions workflow `Build Food Quest PC`
