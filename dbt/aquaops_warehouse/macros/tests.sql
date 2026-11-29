{% test all_true(model, column_name) %}
    select * from {{ model }} where {{ column_name }} is distinct from true
{% endtest %}

{% test all_false(model, column_name) %}
    select * from {{ model }} where {{ column_name }} is distinct from false
{% endtest %}

{% test between(model, column_name, min_value, max_value) %}
    select * from {{ model }} where {{ column_name }} < {{ min_value }} or {{ column_name }} > {{ max_value }}
{% endtest %}

{% test dbt_utils_free_unique_combination(model, columns) %}
    select {{ columns | join(', ') }}, count(*) as n
    from {{ model }}
    group by {{ columns | join(', ') }}
    having count(*) > 1
{% endtest %}
