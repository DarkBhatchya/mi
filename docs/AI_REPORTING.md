# AI-Powered Report Generation

The microgrid simulation system now includes AI-powered report generation using OpenRouter's Grok model.

## Features

The AI report generator provides focused, actionable insights where AI adds the most value:

1. **Automated Generation**: Reports generate automatically when you open the Export tab
2. **Peak Event Analysis**: Deep dive into why peaks occurred and how AI responded
3. **Strategic Patterns**: AI identifies optimization opportunities in your data
4. **Cost-Benefit Analysis**: Detailed economics breakdown with ROI projections
5. **Actionable Recommendations**:
   - Operational parameter tuning
   - Investment guidance
   - Risk mitigation strategies
6. **Concise Format**: Focused on insights over data dumps (~2000 words)

## Setup

### 1. Install Dependencies

The `requests` library is already included in `requirements.txt`. Install it:

```bash
pip install -r requirements.txt
```

### 2. Set Your OpenRouter API Key

You have two options for providing your API key:

#### Option A: Environment Variable (Recommended for CLI/Terminal)

Set the environment variable temporarily in your current terminal session:

```bash
export OPENROUTER_API_KEY='your-openrouter-api-key-here'
```

To make it permanent (add to your shell profile):

```bash
# For bash
echo 'export OPENROUTER_API_KEY="your-openrouter-api-key-here"' >> ~/.bashrc
source ~/.bashrc

# For zsh
echo 'export OPENROUTER_API_KEY="your-openrouter-api-key-here"' >> ~/.zshrc
source ~/.zshrc
```

#### Option B: Set Before Running Streamlit (One-liner)

```bash
OPENROUTER_API_KEY='your-key-here' streamlit run app/streamlit_app.py
```

### 3. Get Your OpenRouter API Key

1. Go to [OpenRouter](https://openrouter.ai/)
2. Sign up or log in
3. Navigate to your API keys section
4. Create a new API key
5. Copy the key

## Usage

### In Streamlit App

1. Run the Streamlit app:
   ```bash
   streamlit run app/streamlit_app.py
   ```

2. Run a simulation or select an existing run

3. Navigate to the "📤 Export" tab

4. **The AI report generates automatically!** (takes 15-30 seconds)

5. Download the report or view the preview

6. Click "🔄 Regenerate Report" if you want a fresh analysis

### Programmatic Usage

You can also generate reports programmatically:

```python
import os
import pandas as pd
import json
from microgrid_ai.reporting import generate_ai_report

# Set API key
os.environ['OPENROUTER_API_KEY'] = 'your-key-here'

# Load simulation data
with open('outputs/run_20240115_143022/metrics.json') as f:
    metrics = json.load(f)

base_ts = pd.read_csv('outputs/run_20240115_143022/sim_baseline.csv')
ai_ts = pd.read_csv('outputs/run_20240115_143022/sim_ai.csv')
explanations = pd.read_csv('outputs/run_20240115_143022/explanations.csv')
test_df = pd.read_csv('outputs/run_20240115_143022/data_test.csv')

# Generate report
report = generate_ai_report(
    run_name='run_20240115_143022',
    metrics=metrics,
    base_ts=base_ts,
    ai_ts=ai_ts,
    explanations=explanations,
    test_df=test_df
)

# Save to file
with open('ai_report.md', 'w') as f:
    f.write(report)
```

## What the AI Report Includes

The Grok-powered report focuses on actionable insights:

### 1. Executive Summary
- Bottom-line results (cost savings, peak reduction)
- Most significant finding or pattern
- Top recommendation
- Key metrics table

### 2. Key Insights (Where AI Shines)

#### Peak Event Analysis
For each of the top 5 peak events:
- **Why it occurred** (weather, time-of-day, load patterns)
- **How AI responded** (specific actions taken)
- **What it reveals** about optimization opportunities

#### Strategic Patterns Discovered
AI identifies 2-3 significant patterns suggesting optimization:
- Time-of-day correlations
- Weather impact on performance
- Battery/HVAC coordination effectiveness
- Surprising findings or missed opportunities

#### Cost-Benefit Deep Dive
Economics explained:
- Where savings came from (demand charge vs energy arbitrage)
- Tradeoffs made (e.g., increased energy for pre-cooling)
- Strategy optimality assessment
- ROI timeline projections

### 3. Actionable Recommendations

#### Operational Optimizations
3-5 specific recommendations:
- Parameter tuning suggestions
- Scheduling/strategy adjustments
- Specific times/conditions to focus on

#### Investment Guidance
- Battery sizing optimization
- Additional equipment worth considering
- Building improvements to amplify savings

#### Risk & Challenges
Key risks and mitigation strategies:
- Comfort violations
- Forecast accuracy impact
- Weather/seasonal considerations

### 4. Conclusion
- Overall performance assessment
- Single most important next step
- Long-term value proposition

## Cost Considerations

Using OpenRouter's Grok 2:
- Approximate cost: $0.01-0.05 per report (very affordable!)
- Fast generation: 15-30 seconds
- Your OpenRouter account will be charged
- Reports are cached per run to avoid regenerating

## Troubleshooting

### Error: "OpenRouter API key not found"

Make sure you've set the environment variable:
```bash
echo $OPENROUTER_API_KEY  # Should show your key
```

If empty, set it:
```bash
export OPENROUTER_API_KEY='your-key-here'
```

### Error: "OpenRouter API error: 401"

Your API key is invalid or expired. Get a new key from [OpenRouter](https://openrouter.ai/).

### Error: "OpenRouter API error: 429"

You've hit the rate limit. Wait a moment and try again, or check your OpenRouter account limits.

### Report Generation Takes Too Long

The AI report typically takes 15-30 seconds. This is normal as Grok is analyzing all your simulation data and generating insights.

### Fallback to Basic Report

If AI generation fails (API issues, missing key, etc.), the system automatically falls back to a basic template report so you're never left without output.

## Advanced Configuration

### Using a Different Model

You can modify the model in the API call if you want to use a different OpenRouter model:

```python
# In src/microgrid_ai/reporting/ai_report.py
# Change the model parameter in _call_openrouter_api()

report = _call_openrouter_api(
    prompt=prompt,
    api_key=api_key,
    model="anthropic/claude-3.5-sonnet"  # Example alternative
)
```

Available alternatives:
- `x-ai/grok-2-1212` (current, fast & affordable)
- `anthropic/claude-3.5-sonnet` (high quality, more expensive)
- `openai/gpt-4o` (balanced)

### Adjusting Output Length

For shorter or longer reports, adjust `max_tokens` in `_call_openrouter_api()`:

```python
payload = {
    "model": model,
    "messages": [...],
    "temperature": 0.7,
    "max_tokens": 4000,  # Adjust: 2000 (short), 4000 (current), 8000 (long)
}
```

## Questions?

For issues or feature requests, open an issue in the repository.
