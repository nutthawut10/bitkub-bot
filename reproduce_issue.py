
from flask import Flask, render_template
from app import create_app

app = Flask(__name__, template_folder='app/templates')
app.secret_key = 'test'

# Mock objects
class MockUser:
    username = "TestUser"
    is_authenticated = True

class MockSettings:
    strategy_type = 'DCA'
    symbol = 'BTC'
    dca_amount = 1000
    dca_interval = 'Daily'
    target_percent = 50
    id = 1

settings = [MockSettings()]
history = []
assets = {'BTC': {'amount': 0.1, 'value': 200000, 'percent': 50}, 'THB': {'amount': 200000, 'value': 200000, 'percent': 50}}
total_balance = 400000
chart_labels = ['BTC', 'THB']
chart_data = [200000, 200000]

context = {
    'current_user': MockUser(),
    'settings': settings,
    'history': history,
    'assets': assets,
    'total_balance': total_balance,
    'chart_labels': chart_labels,
    'chart_data': chart_data
}

if __name__ == "__main__":
    with app.test_request_context('/dashboard'):
        try:
            # Need to mock get_flashed_messages since it might be used in base.html
            app.jinja_env.globals.update(get_flashed_messages=lambda **kwargs: [])
            
            # Need to mock url_for if test_request_context doesn't cover all endpoints used
            # But test_request_context usually handles url_for if the routes exist.
            # Since we didn't register routes/blueprints on this 'app', url_for('main.dashboard') might fail.
            # So we should mock url_for or just define the routes.
            
            # Better approach: Create the actual app instance but disable db
            # But that might require db connection.
            # Let's just mock url_for in the template context or globals.
            
            def mock_url_for(endpoint, **values):
                return f"/{endpoint}"
            
            app.jinja_env.globals['url_for'] = mock_url_for
            
            print("Rendering dashboard_v3.html with context...")
            print(render_template('dashboard_v3.html', **context))
            print("Success rendering dashboard_v3.html!")
        except Exception as e:
            print(f"Error rendering template: {e}")
