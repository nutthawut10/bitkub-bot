
from jinja2 import Environment, FileSystemLoader

env = Environment(loader=FileSystemLoader('app/templates'))
try:
    tmpl = env.get_template('base.html')
    print("base.html compiled successfully")
except Exception as e:
    import traceback
    traceback.print_exc()
