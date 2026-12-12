# Жилищная служба для Android

Приложение на Kotlin и Jetpack Compose при открытии проверяет связь с FastAPI.
Кнопка «Проверить снова» запускает новую проверку. Входа и заявок в приложении пока нет.

## Запуск на Mac

Для сборки нужны Android Studio, платформа SDK 36 и Build Tools 36.0.0.
При первой сборке Gradle загрузит зависимости через интернет.
В Android Studio откройте папку `android/` как проект.

1. В первом терминале из корня репозитория запустите сервер.

   ```bash
   uv sync
   uv run uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```

   Для проверки связи не нужны PostgreSQL, демо-данные и Ollama.
   Для работы с веб-кабинетом используйте [полный запуск](../README.md#локальный-запуск).

2. В Device Manager запустите `Housing_API_36` и дождитесь рабочего стола.
   На новом Mac создайте устройство Pixel 7 с образом Android 16 (API 36, Google APIs).
   Вместо эмулятора можно подключить телефон по USB с включённой отладкой
   и подтвердить доступ для своего Mac.

3. Во втором терминале из корня репозитория настройте доступ к SDK и связь с Mac.

   ```bash
   export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
   export ANDROID_HOME="$HOME/Library/Android/sdk"
   export PATH="$ANDROID_HOME/platform-tools:$PATH"
   adb devices -l
   adb reverse tcp:8000 tcp:8000
   ```

   Команды рассчитаны на одно устройство в состоянии `device`.
   Если устройств несколько, оставьте подключённым только нужное.
   После переподключения повторите `adb reverse`. Сервер остаётся на локальном адресе Mac.

4. Нажмите **Run** в Android Studio, выбрав устройство и модуль `app`.
   Можно собрать, установить и открыть приложение из того же второго терминала.

   ```bash
   cd android
   ./gradlew :app:assembleDebug
   adb install -r app/build/outputs/apk/debug/app-debug.apk
   adb shell am start -n ru.housing.requests/.MainActivity
   ```

## Проверка связи

- При запуске ожидается «Сервер доступен». Приложение отправляет
  `GET http://localhost:8000/api/health` и проверяет HTTP 200 и поля
  `{"service":"housing-service-requests","status":"ok"}`. Для локального
  HTTP в отладочной сборке сделано исключение только для `localhost`.
- Остановите сервер сочетанием Ctrl+C и нажмите «Проверить снова».
  Появится «Нет связи с сервером». Запустите сервер и нажмите «Повторить».
  Связь должна восстановиться без перезапуска приложения.
- Если появился «Неожиданный ответ», проверьте, что на порту 8000 работает
  нужная версия приложения. На Mac ответ можно посмотреть командой
  `curl http://127.0.0.1:8000/api/health`.

После проверки можно убрать перенаправление командой
`adb reverse --remove tcp:8000` и остановить сервер сочетанием Ctrl+C.
