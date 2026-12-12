# Demo narration — Labor Law Posting Intelligence (about 2 minutes)

Times are approximate; each block matches what is on screen.

**[0:00–0:15] Title / Research portal opens**
Every employer in California has to display a wall of federal and state labor law posters. I spent almost four years as a compliance research manager tracking those posters by hand. Agencies move files, rename departments, and quietly publish new versions. This app does that work with Claude and Tavily.

**[0:15–0:35] Health board → Run link health check**
We seeded the database from a real 2022 audit: Federal, California, Virginia and Ontario. First job: check every official link. Many 2022 links are now dead. For example, California's DFEH became the Civil Rights Department, so every old DFEH poster link fails.

**[0:35–1:00] Run recovery on the DFEH poster**
Here's the recovery agent. Tavily maps the agency's site, searches only approved government domains, follows leads, and checks the Wayback Machine for the old file. Claude scores each candidate against the old poster. The new official Civil Rights Department link is found and sent to human QC. Third-party sites are never used as the source.

**[1:00–1:10] Virginia non-compete → Human action queue**
When there's no official source the agent can confirm, it doesn't guess. The item goes to a person, with the full log and the agency's contact.

**[1:10–1:35] QC queue → California Minimum Wage**
Now change detection. The app archives the 2022 minimum wage poster, finds the current one on the Department of Industrial Relations site, and Claude compares them clause by clause. It classifies the change as mandatory or not and writes a plain-language summary. A second Claude pass reviews it, and a person approves it with a checklist.

**[1:35–1:55] Customer portal → Aliso Viejo restaurant**
On the employer side, a 15-person restaurant in Aliso Viejo sees exactly which federal and California postings it needs. They're split into required, conditional and optional, with Prop 65 flagged for restaurants. It also gets version history and answers to questions with official citations.

**[1:55–2:05] Agent log / close**
Every Tavily and Claude call is logged on screen. Official sources only, a human in the loop, and built for small businesses here in Orange County. This is general information, not legal advice.
