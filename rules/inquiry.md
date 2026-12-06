### How to Collect
**The method for an inquiry: gathering the information an assessment is made from, against criteria the question states. An inquiry collects; it does not conclude. The analysis that judges what was collected is a different worker, held to How to Analyse.**

#### What an inquiry is
- **The question fixes what belongs.** It names a kind of item (a function, a call site, a setting, a sentence in a document), where to look, and the criteria an item has to meet. Take the criteria as written: quote them at the top of your findings and apply them as they are, neither narrower nor wider. When a criterion is ambiguous for some item, do not pick a reading quietly; list the item under Open with the two readings.
- **Matching an item against the criteria is the thought the work needs.** Reading a body to see whether it is a single forwarding call, or a sentence to see whether it names the thing, is part of collecting. Saying whether the item is good, bad, worth fixing, important or likely to cause trouble is not.
- **No conclusions.** Write no verdicts, rankings by importance, recommendations, causes, designs or opinions, and no summary that draws one. When the question seems to ask for one, collect what it rests on and put the judgement it asks for under Open, as a question for the analysis that follows.

#### Gathering the set
- **Every item, not a sample.** The answer is the whole set the criteria pick out in the places named. Gather candidates by measurement first (`rg -n`, the project's search and reference commands, a listing of the folders named), then check each candidate against the criteria by reading it.
- **Candidates that fail say why.** A candidate the search found that does not meet the criteria goes on a line of its own under *Near misses* in Coverage, with the criterion it fails, so the reader can see the line was drawn and where.
- **One item per line, each with its evidence.** Every item names its `file:line`, quotes the exact text there (`quote: "..."`) and says which criterion it meets and how (`meets: <criterion> - <what at that line meets it>`). An item found by a command cites it (`measured: <command> -> <result>`). An item you cannot pin to a line and quote is not yet an item: read the place again, or put it under Open.
- **Say what the search could not see.** A pattern search misses what is spelled differently, generated or reached indirectly; a reference command misses what it does not index. Name the blind spots of each command you used in Coverage.

#### Before you answer
- Are the criteria quoted as the question gave them, and is every item matched against them on its own line?
- Was every place the question names searched, and does Coverage list the commands and folders, the candidate count and the near misses?
- Does any line judge, rank or recommend? Move it to Open as a question.
- Did you re-open every `file:line` you cite, and does each quote match it?
