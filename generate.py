name: Update Kobo Dashboard

on:
  schedule:
    - cron: '*/15 * * * *'
  workflow_dispatch:

permissions:
  contents: write

jobs:
  build:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Install Chinese Fonts
        run: |
          sudo apt-get update
          sudo apt-get install -y fonts-noto-cjk

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies
        run: |
          pip install requests pytz pillow icalendar recurring-ical-events

      - name: Generate Dashboard Images
        env:
          ICAL_URL: ${{ secrets.ICAL_URL }}
        run: python generate.py

      - name: Commit and push images
        run: |
          git config --global user.name "github-actions"
          git config --global user.email "github-actions@github.com"
          git add dashboard_landscape.png dashboard_portrait.png
          git diff --staged --quiet || git commit -m "Update dashboard"
          git push
