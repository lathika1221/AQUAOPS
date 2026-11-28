{# distribution and sort keys apply to Redshift only; other adapters ignore them #}
{% macro wh_config(dist=none, sort=none) -%}
    {%- if target.type == 'redshift' -%}
        {{ config(dist=dist, sort=sort) }}
    {%- endif -%}
{%- endmacro %}
