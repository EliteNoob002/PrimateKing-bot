<h1 align="center">
  <img src="docs/media/readme-header.svg" width="680" alt="PrimateKing Bot — Discord-бот сервера «Отлов приматов»">
</h1>

<p align="center">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-2F5C85?style=flat-square&amp;logo=python&amp;logoColor=white">
  <img alt="discord.py 2.7.1" src="https://img.shields.io/badge/discord.py-2.7.1-4651A2?style=flat-square&amp;logo=discord&amp;logoColor=white">
  <img alt="MySQL" src="https://img.shields.io/badge/MySQL-345C71?style=flat-square&amp;logo=mysql&amp;logoColor=white">
  <img alt="SQLAlchemy" src="https://img.shields.io/badge/SQLAlchemy-804A48?style=flat-square&amp;logo=sqlalchemy&amp;logoColor=white">
  <img alt="Pillow" src="https://img.shields.io/badge/Pillow-555868?style=flat-square">
  <img alt="GitHub Actions" src="https://img.shields.io/badge/GitHub_Actions-384865?style=flat-square&amp;logo=githubactions&amp;logoColor=white">
</p>

<table align="center">
  <tbody>
    <tr>
      <td width="320" valign="top">
        <p><strong>Профиль участника</strong> <code>/profile</code></p>
        <p>PNG-карточка с титулом, временем в войсе и списком частых собеседников.</p>
      </td>
      <td width="320" valign="top">
        <p><strong>Голосовая комната</strong> <code>/room</code></p>
        <p>Временный канал, доступ в который выдаёт владелец комнаты.</p>
      </td>
    </tr>
    <tr>
      <td valign="top">
        <p><strong>Текст и изображения</strong></p>
        <p><code>/gpt</code> для ответов и <code>/gpt_art</code> для генерации изображений.</p>
      </td>
      <td valign="top">
        <p><strong>Инструменты сервера</strong></p>
        <p>Журнал удалённых сообщений, ротация статусов и уведомления в Telegram.</p>
      </td>
    </tr>
  </tbody>
</table>

<p align="center"><a href="docs/README.md"><strong>Техническая документация</strong></a></p>

<details>
  <summary>Технологический стек</summary>

<ul>
  <li><strong>Бот и сеть</strong> · Python 3.12, discord.py, Discord Gateway, asyncio, aiohttp, Requests, python-dotenv.</li>
  <li><strong>Хранение данных</strong> · MySQL, PyMySQL, SQLAlchemy, Alembic. Настройки общие с панелью PrimateKing Web.</li>
  <li><strong>Карточки</strong> · Pillow, PNG, шрифт Golos Text.</li>
  <li><strong>Интеграции</strong> · YandexGPT, YandexART, Telegram Bot API, SSH через Paramiko.</li>
  <li><strong>Проверки и сборка</strong> · pytest, Ruff, GitHub Actions. Запуск на Linux через systemd.</li>
</ul>
</details>
