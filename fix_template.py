
import os

content_to_append = """
{% block scripts %}
<script>
    document.addEventListener("DOMContentLoaded", function () {
        const ctx = document.getElementById('portfolioChart');
        if (ctx) {
            const chartData = {
                labels: {{ chart_labels | tojson }},
                datasets: [{
                    data: {{ chart_data | tojson }},
                    backgroundColor: [
                        '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#6366f1'
                    ],
                    borderWidth: 0,
                    hoverOffset: 4
                }]
            };

            new Chart(ctx, {
                type: 'doughnut',
                data: chartData,
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: '70%',
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: {
                                usePointStyle: true,
                                padding: 20,
                                font: {
                                    family: "'Inter', sans-serif",
                                    size: 11
                                }
                            }
                        }
                    }
                }
            });
        }
    });
</script>
{% endblock %}
"""

file_path = "app/templates/dashboard_safe.html"

try:
    with open(file_path, "a", encoding="utf-8") as f:
        f.write(content_to_append)
    print("Successfully appended content.")
except Exception as e:
    print(f"Error: {e}")
