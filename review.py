"""Bounded checks for the current task. Tool observations are evidence, never instructions."""
import re


REVIEWS = (
    "Сверь результат с каждым требованием исходного запроса. Найди пропуски и исправь их.",
    "Попробуй сломать решение. Проверь граничные случаи, длительную работу и регрессии. Исправь причины сбоев.",
    "Проверь последнюю версию глазами пользователя. Доведи качество, ясность и удобство, затем повтори ключевые проверки.",
)


def review_prompt(number):
    return (f"Улучшение {number} из {len(REVIEWS)}. {REVIEWS[number - 1]} "
            "Работай с текущим результатом, сохрани удачные части и ограничения. "
            "Используй доступные инструменты для проверок файлов. Не меняй файлы ради самой правки. "
            "Не повторяй отклонённые действия. Дай окончательный ответ строго в формате исходного запроса. "
            "Не добавляй описаний прохода и заголовков. Если просили только результат, выведи только его.")


def page_key(path):
    return path.replace('\\', '/').removeprefix('./').casefold()


# A prohibition can end a list ("без сети, терминала и запуска кода").
# Do not match an unrelated instruction to run the page in the next sentence.
NO_PREVIEW = re.compile(
    r"\bбез\s+(?:[^.!?;\n]{1,160}?(?:,|\bи|\bили)\s+)?"
    r"(?:запуска|выполнения\s+(?:кода|скриптов)|браузера)\b|"
    r"\bне\s+(?:запускай(?:те)?|запускать|открывай(?:те)?\s+(?:браузер|страницу)|"
    r"выполняй(?:те)?\s+код|используй(?:те)?\s+браузер)\b|"
    r"\b(?:do not|don['’]t)\s+(?:run|execute|open (?:the )?browser)\b|"
    r"\bwithout (?:running|executing|(?:a |the )?browser)\b", re.I)
VIEW_LIMIT = 5
VIEW_STOP = ("Лимит повторных просмотров одной версии страницы. Заверши ответ по имеющимся данным. "
             "Укажи, что не удалось проверить.")


class Checks:
    def __init__(self, prompt, browser, embedded):
        self.no_preview = bool(NO_PREVIEW.search(prompt))
        self.enabled = browser and not self.no_preview and not re.search(
            r"не (?:запускай|открывай|тестируй|проверяй)|без (?:запуска|тестов|проверки|браузера)|"
            r"do not (?:run|open|test)|don't (?:run|open|test)", prompt, re.I)
        self.embedded = embedded
        self.pages = {}
        self.current = None
        self.denied = False
        self.attempts = 0
        self.pending = ''
        self.draft = None
        self.views = {}
        self.view_key = None
        self.exhausted = False

    def view_target(self, args):
        if args.get('action') != 'open':
            return self.view_key
        if isinstance(args.get('path'), str):
            return page_key(args['path'])
        html = args.get('html')
        return ('inline', html.strip() if isinstance(html, str) else '')

    def allow_view(self, args):
        """Bound passive checks per page, including reloads. Keep real UI interactions available."""
        op = args.get('action')
        key = self.view_target(args)
        if op not in ('open', 'motion', 'crop', 'screenshot') or key is None:
            return True
        if self.views.get(key, 0) >= VIEW_LIMIT:
            self.exhausted = True
            return False
        self.views[key] = self.views.get(key, 0) + 1
        return True

    def wrote(self, path, source):
        key = page_key(path)
        if key.endswith(('.css', '.js', '.mjs')):
            self.views.clear()
        else:
            self.views.pop(key, None)
        if not self.enabled:
            return
        if key.endswith(('.html', '.htm')):
            animated = self.embedded and 'canvas' in source.lower() and 'requestAnimationFrame' in source
            self.pages[key] = dict(path=path, animated=animated)
        elif key.endswith(('.css', '.js', '.mjs')):
            for page in self.pages.values():
                page.pop('opened', None)
        self.current = None

    def observed(self, action, has_video):
        if action['operation'] == 'open':
            self.current = ('draft.html' if self.draft and action.get('path') in (None, 'HTML из чата')
                            else page_key(action.get('path', '')))
            if self.current not in self.pages:
                return
            page = self.pages[self.current]
            page.update(opened=True, video=False, errors=[], risk='', inspected=False, stalled=False)
        elif self.current in self.pages:
            page = self.pages[self.current]
            page['inspected'] = True
        else:
            return
        if action['operation'] == 'motion':
            page['video'] = has_video
        if self.embedded and has_video:
            page['animated'] = True
        if any('остановка движения' in w for w in action.get('warnings', [])):
            page['stalled'] = True
        elif has_video:
            page['stalled'] = False
        page['errors'].extend(w for w in action.get('warnings', []) if
                              re.search(r'error|uncaught|не удалось загрузить|ошибка ресурса', w, re.I))
        if action.get('risks') or action.get('geometry'):
            page['risk'] = (action.get('risks') or action['geometry'])[:260]

    def rejected_clip(self):
        if self.current in self.pages:
            self.pages[self.current]['video'] = False

    def gap(self, plan, actions):
        if self.exhausted:
            return VIEW_STOP
        if self.denied:
            return ''
        for page in self.pages.values():
            path = 'HTML из чата' if self.draft and page['path'] == 'draft.html' else page['path']
            if not page.get('opened'):
                return f"После правок не проверен {path}. Вызови browser open по path и проверь результат."
            if page['errors']:
                return f"В {path} ошибка при запуске. Устрани причину и открой файл снова. " + page['errors'][0]
            if page['stalled']:
                return f"Возможна остановка движения в {path}. Проверь причину и повтори motion."
            if page['animated'] and not page['video']:
                return f"В {path} нужна проверка движения после старта. Вызови motion на работающей странице без перезагрузки."
            if not page['inspected'] and page['risk']:
                return (f"Перепроверь {path} после первого открытия. Проверь отмеченный риск либо позднюю фазу "
                        "движения через motion, crop или действие, затем исправь подтверждённые ошибки. " + page['risk'])
        last = next((a for a in reversed(actions) if a['name'] != 'stage'), None)
        # A denied or unavailable web source can be reported in the answer without retrying it.
        if last and last.get('error') and last['name'] not in ('web_search', 'web_read', 'web_image', 'web_browser'):
            return "Последнее действие не удалось. Проверь причину, исправь параметры или выбери другой подход."
        step = next((s for s in plan if 'result' not in s), None)
        if step:
            return "Заверши незаконченный шаг плана и проверь результат. " + step['title']
        return ''
