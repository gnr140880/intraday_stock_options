"""
News Fetcher Module
Fetches market news from RSS feeds and performs sentiment analysis.
"""
import feedparser
import logging
import threading
import re
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

IST = timezone(timedelta(hours=5, minutes=30))

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import RSS_FEEDS, BULLISH_KEYWORDS, BEARISH_KEYWORDS

logger = logging.getLogger(__name__)

_cache = {
    'news': [],
    'sentiment_summary': {},
    'last_updated': None,
}
_lock = threading.Lock()


def analyze_sentiment(text):
    """
    Analyze sentiment of news text using keyword matching.
    Returns: 'BULLISH', 'BEARISH', or 'NEUTRAL'
    """
    if not text:
        return 'NEUTRAL'

    text_lower = text.lower()

    bullish_count = sum(1 for kw in BULLISH_KEYWORDS if kw in text_lower)
    bearish_count = sum(1 for kw in BEARISH_KEYWORDS if kw in text_lower)

    if bullish_count > bearish_count + 1:
        return 'BULLISH'
    elif bearish_count > bullish_count + 1:
        return 'BEARISH'
    elif bullish_count > bearish_count:
        return 'BULLISH'
    elif bearish_count > bullish_count:
        return 'BEARISH'
    else:
        return 'NEUTRAL'


def parse_publish_date(entry):
    """Parse published date from RSS entry"""
    date_str = entry.get('published', entry.get('updated', ''))
    if not date_str:
        return datetime.now(timezone.utc)

    try:
        return parsedate_to_datetime(date_str)
    except Exception:
        try:
            # Try common formats
            for fmt in ['%a, %d %b %Y %H:%M:%S %z', '%Y-%m-%dT%H:%M:%S%z', '%Y-%m-%d %H:%M:%S']:
                try:
                    return datetime.strptime(date_str, fmt)
                except ValueError:
                    continue
        except Exception:
            pass
    return datetime.now(timezone.utc)


def clean_html(text):
    """Remove HTML tags from text"""
    if not text:
        return ''
    clean = re.sub(r'<[^>]+>', '', text)
    clean = re.sub(r'\s+', ' ', clean).strip()
    return clean


def fetch_rss_feed(source_name, feed_url):
    """Fetch news from a single RSS feed"""
    articles = []
    try:
        feed = feedparser.parse(feed_url)
        for entry in feed.entries[:15]:  # Limit per source
            title = clean_html(entry.get('title', ''))
            summary = clean_html(entry.get('summary', entry.get('description', '')))
            link = entry.get('link', '')
            pub_date = parse_publish_date(entry)

            # Analyze sentiment on title + summary
            combined_text = f"{title} {summary}"
            sentiment = analyze_sentiment(combined_text)

            articles.append({
                'title': title,
                'summary': summary[:200] if summary else '',
                'source': source_name,
                'link': link,
                'published': pub_date.strftime('%a, %d %b %Y %H:%M:%S %z') if pub_date else '',
                'published_dt': pub_date,
                'sentiment': sentiment,
            })

        logger.info(f"Fetched {len(articles)} articles from {source_name}")
    except Exception as e:
        logger.error(f"Error fetching RSS from {source_name}: {e}")

    return articles


def fetch_all_news():
    """Fetch news from all configured RSS feeds"""
    all_news = []

    for source_name, feed_url in RSS_FEEDS.items():
        articles = fetch_rss_feed(source_name, feed_url)
        all_news.extend(articles)

    # Filter to only today's news (using IST for India market)
    today_ist = datetime.now(IST).date()
    all_news = [a for a in all_news if a.get('published_dt') and a['published_dt'].astimezone(IST).date() == today_ist]

    # Sort by publish date (newest first)
    all_news.sort(key=lambda x: x.get('published_dt', datetime.min.replace(tzinfo=timezone.utc)), reverse=True)

    # Remove datetime objects (not JSON serializable)
    for article in all_news:
        if 'published_dt' in article:
            del article['published_dt']

    # Calculate sentiment summary
    bullish = sum(1 for a in all_news if a['sentiment'] == 'BULLISH')
    bearish = sum(1 for a in all_news if a['sentiment'] == 'BEARISH')
    neutral = sum(1 for a in all_news if a['sentiment'] == 'NEUTRAL')

    sentiment_summary = {
        'bullish': bullish,
        'bearish': bearish,
        'neutral': neutral,
        'total': len(all_news),
    }

    with _lock:
        _cache['news'] = all_news
        _cache['sentiment_summary'] = sentiment_summary
        _cache['last_updated'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    logger.info(f"News fetched: {len(all_news)} articles | B:{bullish} N:{neutral} Be:{bearish}")
    return all_news, sentiment_summary


def get_cached_news():
    """Get cached news data"""
    with _lock:
        return _cache['news'], _cache['sentiment_summary'], _cache['last_updated']
