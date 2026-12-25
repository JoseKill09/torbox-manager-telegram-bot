"""Páginas de ejemplo con la forma que tienen los sitios (para probar los lectores HTML/RSS sin red)."""
HL = "1a" * 20
HE = "2b" * 20
HM = "3c" * 20
HX = "4d" * 20
HT = "5e" * 20
HD = "6f" * 20

LIME_RSS = f"""<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>LimeTorrents</title>
<item><title>Ubuntu 24.04 Desktop amd64</title><category>Applications</category><pubDate>Mon, 06 May 2024 10:00:00 +0000</pubDate>
<guid>https://www.limetorrents.lol/Ubuntu-24-04-torrent-1.html</guid><link>https://www.limetorrents.lol/Ubuntu-24-04-torrent-1.html</link>
<description>Seeds: 120 , Leechers 7 </description><size>6012954214</size>
<enclosure url="http://itorrents.org/torrent/{HL.upper()}.torrent?title=Ubuntu-24-04" length="6012954214" type="application/x-bittorrent" /></item>
<item><title>Sin hash</title><link>https://x.test/a.html</link><description>Seeds: 1 , Leechers 0</description></item>
</channel></rss>"""

EZTV_HTML = f"""<html><body><table class="forum_header_border">
<tr name="hover" class="forum_header_border"><td class="forum_thread_post"><a href="/shows/1/x/">X</a></td>
<td class="forum_thread_post"><a href="/ep/1/show-s01e01-1080p/" title="Show S01E01 1080p WEB H264 [eztv]" class="epinfo">Show S01E01 1080p WEB H264</a></td>
<td class="forum_thread_post"><a href="magnet:?xt=urn:btih:{HE}&amp;dn=Show.S01E01.1080p&amp;tr=udp%3A%2F%2Ftracker.test%3A80" class="magnet" title="Magnet Link"></a></td>
<td class="forum_thread_post_end" align="center">1.2 GB</td><td align="center" class="forum_thread_post">2 days</td><td align="center" class="forum_thread_post_end"><font color="green">345</font></td></tr>
<tr><td>sin magnet</td></tr></table></body></html>"""

MAGNETDL_HTML = f"""<html><body><table class="download"><tbody>
<tr><td class="m"><a href="magnet:?xt=urn:btih:{HM}&amp;dn=Big+Movie+2023+1080p&amp;tr=udp%3A%2F%2Ft.test"><img/></a></td>
<td class="n"><a href="/download/movies/big-movie/" title="Big Movie 2023 1080p">Big Movie 2023 1080p</a></td>
<td>2 weeks</td><td>Movies</td><td>1</td><td>2.5 GB</td><td class="s">88</td><td class="l">9</td></tr></tbody></table></body></html>"""

X1337_LIST = """<html><body><table class="table-list"><tbody>
<tr><td class="coll-1 name"><a href="/sub/2/0/" class="icon"><i class="flaticon-movie"></i></a><a href="/torrent/111/big-movie-2023-1080p/">Big Movie 2023 1080p</a></td>
<td class="coll-2 seeds">500</td><td class="coll-3 leeches">12</td><td class="coll-date">May. 6th '24</td><td class="coll-4 size mob-uploader">3.1 GB<span class="seeds">500</span></td><td class="coll-5 uploader">x</td></tr>
<tr><td class="coll-1 name"><a href="/sub/2/0/" class="icon"></a><a href="/torrent/222/other-movie/">Other Movie</a></td>
<td class="coll-2 seeds">5</td><td class="coll-3 leeches">0</td><td class="coll-date">x</td><td class="coll-4 size mob-uploader">700.5 MB</td></tr>
</tbody></table></body></html>"""

X1337_DETAIL = f"""<html><body><ul><li><a href="magnet:?xt=urn:btih:{HX}&amp;dn=Big+Movie&amp;tr=udp%3A%2F%2Ft.test">Magnet Download</a></li></ul></body></html>"""

TORLOCK_LIST = """<html><body><table class="table table-striped"><tr><th>Name</th></tr>
<tr><td><div><a href="/torrent/333/big-show-s01.html"><b>Big</b> Show S01 720p</a></div></td><td class="td">1d</td><td class="tdnormal">x</td>
<td class="ts">1.5 GB</td><td class="tul">64</td><td class="tdl">3</td></tr></table></body></html>"""

TORLOCK_DETAIL = f"""<html><body><a href="magnet:?xt=urn:btih:{HT}&amp;dn=Big+Show">magnet</a></body></html>"""

TD_RSS = f"""<?xml version="1.0"?><rss version="2.0"><channel>
<item><title>Some Book PDF</title><category>Books</category><pubDate>Mon, 06 May 2024 10:00:00 +0000</pubDate>
<info_hash>{HD.upper()}</info_hash><seeders>15</seeders><leechers>2</leechers><size>12345678</size><link>https://x.test/t/1</link></item></channel></rss>"""

CLOUDFLARE = "<html><head><title>Just a moment...</title></head><body>challenge-platform</body></html>"
EMPTY_HTML = "<html><body><table></table></body></html>"
EMPTY_RSS = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'

X1337_EMPTY = "<html><head><title>Search for nada | 1337x</title></head><body>No results were returned.</body></html>"
