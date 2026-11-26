"""Browser smoke test: minimal navigation to frontend."""
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
import sys

opts = Options(); opts.add_argument('-headless')
d = webdriver.Firefox(options=opts, service=Service('/snap/bin/geckodriver'))
try:
    d.get('http://127.0.0.1:3000/')
    state = d.execute_script('return document.readyState')
    title = d.execute_script('return document.title')
    print(f'SMOKE: readyState={state} title={title!r}')
    assert state == 'complete', f'Expected complete, got {state}'
    print('SMOKE: PASS')
finally:
    d.quit()
print('SMOKE: CLEAN_EXIT')
