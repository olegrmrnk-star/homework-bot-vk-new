import os
import sys
import time
import logging
import random

import requests
import vk_api


from dotenv import load_dotenv
from http import HTTPStatus

# Загружаем переменные окружения
load_dotenv()

# Настраиваем логирование
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)

logger = logging.getLogger(__name__)

PRACTICUM_TOKEN = os.getenv('PRACTICUM_TOKEN')
VK_TOKEN = os.getenv('VK_TOKEN')
VK_USER_ID = os.getenv('VK_USER_ID')

RETRY_PERIOD = 600
RANDOM_ID_MAX = 100000
ENDPOINT = 'https://practicum.yandex.ru/api/user_api/homework_statuses/'
HEADERS = {'Authorization': f'OAuth {PRACTICUM_TOKEN}'}


HOMEWORK_VERDICTS = {
    'approved': 'Работа проверена: ревьюеру всё понравилось. Ура!',
    'reviewing': 'Работа взята на проверку ревьюером.',
    'rejected': 'Работа проверена: у ревьюера есть замечания.'
}


def check_tokens():
    """Проверка доступности переменных окружения."""
    missing_tokens = []
    if not PRACTICUM_TOKEN:
        missing_tokens.append('PRACTICUM_TOKEN')
    if not VK_TOKEN:
        missing_tokens.append('VK_TOKEN')
    if not VK_USER_ID:
        missing_tokens.append('VK_USER_ID')

    if missing_tokens:
        # Логируем критическую ошибку
        logger.critical(
            f'Отсутствуют следующие переменные окружения:'
            f'{", ".join(missing_tokens)}'
        )
        # ВАЖНО: Выбрасываем исключение, чтобы остановить выполнение main()
        raise Exception(
            f'Критическая ошибка:'
            f'Отсутствуют следующие переменные окружения:'
            f'{", ".join(missing_tokens)}'
        )


def send_message(vk, message):
    """Отправляем сообщение в VK-чат."""
    try:
        vk.messages.send(
            user_id=VK_USER_ID,
            message=message,
            random_id=random.randint(0, RANDOM_ID_MAX)
        )
        logger.debug(f"Бот отправил сообщение: {message}")
    except Exception as error:
        logger.error(f"Сбой при отправке сообщения в VK: {error}")


def get_api_answer(timestamp):
    """Делаем запрос к единственному эндпоинту API-сервиса."""
    url = ENDPOINT
    headers = {'Authorization': f'OAuth {PRACTICUM_TOKEN}'}
    params = {'from_date': timestamp}

    try:
        response = requests.get(url, headers=headers, params=params)

    except requests.RequestException as e:
        # Сюда попадут только сетевые ошибки
        # (таймаут, DNS, соединение и т.д.)
        raise Exception(f'Ошибка запроса к API: {e}')
    # Ручная проверка статуса — не используем raise_for_status()
    if response.status_code != HTTPStatus.OK:
        # Не перехватываем здесь: исключение должно дойти до теста
        raise (
            f'HTTP {response.status_code}: {response.reason}'
        )

    return response.json()  # возвращаем ответ как словарь


def check_response(response):
    """Проверяет, что ответ API содержит ожидаемые данные."""
    if not isinstance(response, dict):
        error_msg = f'Ответ API не является словарем: {type(response)}'
        raise TypeError(error_msg)

    if 'homeworks' not in response:
        error_msg = 'В ответе API отсутствует обязательный ключ "homeworks"'
        raise TypeError(error_msg)

    if not isinstance(response['homeworks'], list):
        error_msg = (
            f'Значение ключа "homeworks" не является списком: '
            f'{type(response["homeworks"])}'
        )
        raise TypeError(error_msg)

    return response['homeworks']


def parse_status(homework):
    """
    Извлекает статус домашней работы.
    И возвращает сообщение для отправки в VK.
    """
    status = homework.get('status')

    if status not in HOMEWORK_VERDICTS:
        raise ValueError(f'Обнаружен неожиданный статус работы: {status}')

    verdict = HOMEWORK_VERDICTS[status]

    # Проверяем наличие ключа
    if 'homework_name' not in homework:
        raise KeyError('В ответе API отсутствует ключ "homework_name"')

    homework_name = homework['homework_name']
    if not homework_name:
        raise ValueError('Значение ключа "homework_name" пустое')

    return f'Изменился статус проверки работы "{homework_name}". {verdict}'


def handle_error(error, vk, last_error_message):
    """
    Обрабатывает ошибки.

    Логирует и отправляет уведомление, если ошибка новая.
    """
    error_msg = f'Сбой в работе программы: {error}'
    logger.error(error_msg)

    if error_msg != last_error_message:
        try:
            send_message(vk, error_msg)
        except Exception as send_error:
            logger.error(
                f'Не удалось отправить уведомление об ошибке в VK:'
                f'{send_error}'
            )

    return error_msg


def main():
    """Основная логика работы бота."""
    check_tokens()  # Проверяем токены
    # Создаём сессию для бота — только здесь, как требуют тесты
    vk_session = vk_api.VkApi(token=VK_TOKEN)
    vk = vk_session.get_api()

    last_homeworks = {}  # Инициализируем пустым словарём
    timestamp = int(time.time())

    # Флаг, чтобы не спамить одинаковыми ошибками
    last_error_message = None

    while True:
        try:
            api_response = get_api_answer(timestamp)  # Получаем данные от API
            if api_response is None:
                raise Exception("Не удалось получить ответ от API")

            homeworks = check_response(api_response)

            if not homeworks:
                logger.debug('Новых домашних работ — нет')
            else:
                # Берём только самую свежую работу (индекс 0)
                latest = homeworks[0]
                homework_id = latest['id']
                current_status = latest['status']

                # Логика проверки изменений — только для одной работы
                if homework_id not in last_homeworks:
                    # Новая работа
                    message = parse_status(latest)
                    send_message(vk, message)
                elif current_status != last_homeworks[homework_id]:
                    # Статус изменился
                    message = parse_status(latest)
                    send_message(vk, message)

                # Обновляем состояние только для самой свежей работы
                last_homeworks[homework_id] = current_status

            if 'current_date' in api_response:
                timestamp = api_response['current_date']

        except Exception as error:
            last_error_message = handle_error(error, vk, last_error_message)

        # time.sleep() должен быть прямо здесь — требование тестов
        finally:
            time.sleep(RETRY_PERIOD)


if __name__ == '__main__':
    main()
