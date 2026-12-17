'''Telegram entrypoint for the Hindsight personal assistant.

Run with ``hindsight-telegram-bot`` or ``python -m hindsight_telegram_bot.bot``.
'''

from __future__ import annotations

import logging
import os
from collections.abc import Sequence

import httpx
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .memory import MemoryHit, MemoryService, build_memory_service

LOGGER = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    'You are a personal Telegram assistant with long-term memory provided by Hindsight. '
    'A MEMORY block is injected before the user turn: it holds facts and preferences '
    'recalled from earlier conversations with THIS user. Use it silently and never '
    'announce it. When memory conflicts with generic defaults, follow memory. '
    'Answer in the language the user writes in and keep replies short and concrete.'
)

HELP_TEXT = (
    '👋 我是接入了 Hindsight 长期记忆的私人助理。\n'
    '跟我正常聊天就行，我会跨会话记住你的偏好。\n\n'
    '命令：\n'
    '  /remember <内容>  手动写入一条记忆\n'
    '  /recall <关键词>  查看我记住的相关内容\n'
    '  /forget           清空你在这台 bot 上的全部记忆\n'
)


def get_memory(context: ContextTypes.DEFAULT_TYPE) -> MemoryService:
    return context.application.bot_data['memory']


def should_remember(text: str) -> bool:
    '''Cheap heuristic: keep real sentences, drop command echoes and one-liners.'''
    stripped = text.strip()
    return len(stripped) >= 8 and not stripped.startswith('/')


async def generate_reply(user_text: str, hits: Sequence[MemoryHit]) -> str:
    '''Compose the answer. Without an LLM key we degrade to echoing memories.'''
    api_key = os.getenv('OPENAI_API_KEY', '').strip()
    if not api_key:
        if hits:
            bullets = '\n'.join(f'• {hit.text}' for hit in hits)
            return f'⚠️ 未配置 OPENAI_API_KEY，以下是检索到的相关记忆：\n\n{bullets}'
        return '⚠️ 未配置 OPENAI_API_KEY，且本次没有检索到相关记忆。'

    memory_block = '\n'.join(f'- {hit.text}' for hit in hits) or '(empty)'
    base_url = os.getenv('OPENAI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
    payload = {
        'model': os.getenv('OPENAI_MODEL', 'gpt-4o-mini'),
        'temperature': 0.4,
        'messages': [
            {'role': 'system', 'content': SYSTEM_PROMPT},
            {'role': 'system', 'content': f'MEMORY:\n{memory_block}'},
            {'role': 'user', 'content': user_text},
        ],
    }
    headers = {'Authorization': f'Bearer {api_key}'}

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(f'{base_url}/chat/completions', json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
    except httpx.HTTPError as exc:
        LOGGER.error('LLM request failed: %s', exc)
        return '⚠️ 调用模型时出错了，请稍后再试。'

    try:
        return str(data['choices'][0]['message']['content']).strip()
    except (KeyError, IndexError, TypeError) as exc:
        LOGGER.error('Unexpected LLM response shape (%s): %s', exc, data)
        return '⚠️ 模型返回了无法解析的内容。'


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(HELP_TEXT)


async def cmd_remember(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    text = ' '.join(context.args or []).strip()
    if not text:
        await message.reply_text('用法：/remember 我更喜欢简洁的中文回答')
        return
    await get_memory(context).remember(user.id, text, {'origin': 'manual'})
    await message.reply_text('✅ 已记住。')


async def cmd_recall(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    query = ' '.join(context.args or []).strip()
    hits = await get_memory(context).recall(user.id, query, limit=8)
    if not hits:
        await message.reply_text('暂时没有相关记忆。')
        return
    lines = '\n'.join(f'{index}. {hit.text}' for index, hit in enumerate(hits, 1))
    await message.reply_text('🧠 相关记忆：\n' + lines)


async def cmd_forget(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    await get_memory(context).forget(user.id)
    await message.reply_text('🧹 已清空你的记忆。')


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or not message.text:
        return

    memory = get_memory(context)
    await context.bot.send_chat_action(chat_id=message.chat_id, action=ChatAction.TYPING)

    try:
        hits = await memory.recall(user.id, message.text, limit=6)
        reply = await generate_reply(message.text, hits)
    except Exception:
        LOGGER.exception('Failed to answer message from user %s', user.id)
        await message.reply_text('⚠️ 处理这条消息时出错了，请看服务端日志。')
        return

    await message.reply_text(reply)

    if should_remember(message.text):
        try:
            await memory.remember(user.id, message.text, {'origin': 'chat', 'chat_id': message.chat_id})
        except Exception:
            LOGGER.exception('Failed to persist memory for user %s', user.id)


def main() -> None:
    logging.basicConfig(
        level=os.getenv('LOG_LEVEL', 'INFO').upper(),
        format='%(asctime)s %(levelname)s %(name)s %(message)s',
    )

    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:  # pragma: no cover
        LOGGER.debug('python-dotenv not installed, skipping .env loading')

    token = os.getenv('TELEGRAM_BOT_TOKEN', '').strip()
    if not token:
        raise SystemExit('TELEGRAM_BOT_TOKEN is not set. Copy .env.example to .env first.')

    app: Application = ApplicationBuilder().token(token).build()
    app.bot_data['memory'] = build_memory_service()

    app.add_handler(CommandHandler('start', cmd_start))
    app.add_handler(CommandHandler('help', cmd_start))
    app.add_handler(CommandHandler('remember', cmd_remember))
    app.add_handler(CommandHandler('recall', cmd_recall))
    app.add_handler(CommandHandler('forget', cmd_forget))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))

    LOGGER.info('Hindsight Telegram bot starting (long polling)')
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()
