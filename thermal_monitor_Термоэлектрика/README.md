# thermal_monitor_v12_logicfix — service build

Финальная сервисная сборка для Raspberry Pi 4.

## Что внутри
- веб-интерфейс на `http://IP_RPI:8000`
- одна ROI с перемещением и изменением размера мышкой
- интеграция ESP32 по USB serial (`/dev/ttyUSB0` по умолчанию)
- профиль эксперимента: стартовая температура, конечная температура, длительность
- графики температуры, светлоты и `I(T)`
- расчёт `d[I]`, `d[T]`, `tg(a)`
- готовый `systemd` unit
- скрипт установки сервиса

## Быстрый запуск вручную
```bash
cd ~/thermal_monitor_v12_logicfix_service
cp -n config.sample.json config.json
python3 -m uvicorn app:app --host 0.0.0.0 --port 8000
```

## Установка как systemd service
```bash
cd ~/thermal_monitor_v12_logicfix_service
cp -n config.sample.json config.json
chmod +x install_service.sh
./install_service.sh
```

## Проверка статуса
```bash
sudo systemctl status thermal-monitor.service
journalctl -u thermal-monitor.service -f
```

## Где открыть в сети
```bash
hostname -I
```
Потом открыть в браузере:
```text
http://IP_RPI:8000
```

## Важно
Перед установкой проверь `config.json`, особенно:
- `heater.serial_port` — обычно `/dev/ttyUSB0`
- `camera_index` — индекс Logitech-камеры

## Удаление сервиса
```bash
sudo systemctl disable --now thermal-monitor.service
sudo rm -f /etc/systemd/system/thermal-monitor.service
sudo systemctl daemon-reload
```


Выключение Raspberry Pi из интерфейса
-----------------------------------
Кнопка «Отключить систему» использует helper `/usr/local/bin/thermal-monitor-poweroff` и sudoers-правило, которые устанавливаются скриптом `install_service.sh`.

Диапазон эксперимента
---------------------
Профиль эксперимента теперь задаётся в диапазоне 30–150 °C.
Важно: если прошивка ESP32 пока ограничивает AUTO-команды нижним порогом 70 °C, для фактической работы ниже 70 °C потребуется обновить прошивку контроллера.


Дополнения v14:
- средняя температура рассчитывается как среднее двух MAX6675 и показывается в UI с шагом 0.25 °C;
- фиксация потемнения сделана более чувствительной за счёт фильтрации L* и более мягких порогов по умолчанию.
