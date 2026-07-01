def eastmoney_urls(code: str) -> dict[str, str]:
    """Return human-facing source pages for one fund share class."""
    return {
        "overview": f"https://fundf10.eastmoney.com/jbgk_{code}.html",
        "fees": f"https://fundf10.eastmoney.com/jjfl_{code}.html",
        "nav": f"https://fundf10.eastmoney.com/jjjz_{code}.html",
        "holdings": f"https://fundf10.eastmoney.com/ccmx_{code}.html",
        "akshare_docs": "https://akshare.akfamily.xyz/data/fund/fund_public.html",
    }
