---
name: d3-visualization
description: Use the bundled D3.js library for responsive notebook charts and figures.
scope: agents-inline
---

# D3 notebook figures

Use D3.js for notebook plots unless the user asks for a different library or
rendering method. Use the actual data, label axes and units, and keep the
figure code alongside its Python data preparation in the cell.

GusNotebook provides `window.d3` (D3.js 7.9.0) before each notebook HTML
output's scripts execute. Use `display(HTML(...))` with inline markup and
JavaScript. No CDN, install, or external script is needed. Serialize Python
data with `json.dumps(data, allow_nan=False).replace("<", "\\u003c")` to keep
the payload safe inside a script tag. Use a distinct root ID for each chart,
scope JavaScript in an IIFE, and scope CSS to the visualization.

Use an SVG viewBox that scales with the available width. For a slide, aim for
about 700 × 430 px overall for a single plot or 600 × 400 px each for two
side-by-side plots. Allow room for axis labels and legends. Give the
`.viz-root` container a transparent background with no margin or padding.
Draw marks and labels in their final state immediately. Avoid transitions,
animation timers, and delayed reveals unless the user asks for animation.

## Example

```python
import json
from IPython.display import HTML, display

# Replace this example data and labels with the user's actual data.
data = [{"label": "A", "value": 18}, {"label": "B", "value": 32}, {"label": "C", "value": 24}]
payload = json.dumps(data, allow_nan=False).replace("<", "\\u003c")
display(HTML("""<div class="viz-root" id="chart" style="background:none;margin:0;padding:0"></div><script>
(() => {
  const data = """ + payload + """;
  const width = 640, height = 320;
  const margin = {top: 36, right: 20, bottom: 48, left: 56};
  const svg = d3.select('#chart').append('svg')
    .attr('viewBox', `0 0 ${width} ${height}`).attr('role', 'img')
    .attr('aria-label', 'Values by category').style('width', '100%');
  svg.append('title').text('Values by category');
  const x = d3.scaleBand().domain(data.map(d => d.label))
    .range([margin.left, width - margin.right]).padding(0.25);
  const y = d3.scaleLinear().domain([0, d3.max(data, d => d.value) || 1])
    .nice().range([height - margin.bottom, margin.top]);
  svg.append('g').attr('transform', `translate(0,${height - margin.bottom})`)
    .call(d3.axisBottom(x));
  svg.append('g').attr('transform', `translate(${margin.left},0)`)
    .call(d3.axisLeft(y).ticks(5));
  svg.selectAll('rect.bar').data(data).join('rect').attr('class', 'bar')
    .attr('x', d => x(d.label)).attr('y', d => y(d.value))
    .attr('width', x.bandwidth()).attr('height', d => y(0) - y(d.value))
    .attr('fill', '#3978b5').append('title').text(d => `${d.label}: ${d.value}`);
  svg.append('text').attr('x', margin.left).attr('y', 20).text('Values by category');
  svg.append('text').attr('x', width / 2).attr('y', height - 6)
    .attr('text-anchor', 'middle').text('Category');
  svg.append('text').attr('transform', 'rotate(-90)').attr('x', -height / 2)
    .attr('y', 16).attr('text-anchor', 'middle').text('Value');
})();
</script>"""))
```
