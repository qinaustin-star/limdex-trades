"""Bulk Review uses the same controls/data without repeated inventory scans."""
from tests.test_compact_review import CompactReviewTests


class ReviewSpeedTests(CompactReviewTests):
    def test_financial_format_cache_distinguishes_negative_zero(self):
        self.generate()
        self.page.evaluate("""()=>{
          const t=state.results[0];
          t.review={...t.review,give_value:-0,get_value:0,give_rap:0,get_rap:0};
          renderReview();
        }""")
        self.assertEqual(self.page.locator('#reviewList [data-stat="value"]').get_attribute("title"),"Value: -0 → 0")

    def test_bulk_review_and_search_do_not_rescan_inventory_per_trade(self):
        self.generate_mixed()
        result = self.page.evaluate("""() => {
          const template=state.results[0];
          state.inv=Array.from({length:500},(_,i)=>({asset_id:10000+i,name:'Synthetic '+i}));
          state.inv.push({asset_id:101,name:'First copy',acronym:'FIRSTALIAS',search_aliases:['copy-alias']});
          state.inv.push({asset_id:101,name:'Second copy',acronym:'WRONGALIAS'});
          let scanned=0;
          state.inv.find=function(...args){scanned+=this.length;return Array.prototype.find.apply(this,args);};
          state.results=Array.from({length:3000},(_,i)=>({...template,contributionId:'bulk-'+i,group_name:'Bulk '+i}));
          $('reviewSearch').value='';
          const originalFormat=Number.prototype.toLocaleString;
          let formats=0;
          Number.prototype.toLocaleString=function(...args){formats++;return originalFormat.apply(this,args);};
          try{renderReview();}finally{Number.prototype.toLocaleString=originalFormat;}
          const count=$('reviewList').querySelectorAll('.trade-row').length;
          $('reviewSearch').value='copy-alias';filterReview();
          const found=[...$('reviewList').children].filter(x=>x.classList.contains('trade-row')&&x.style.display!=='none').length;
          $('reviewSearch').value='WRONGALIAS';filterReview();
          const wrong=[...$('reviewList').children].filter(x=>x.classList.contains('trade-row')&&x.style.display!=='none').length;
          clearReviewSearch();
          const restored=[...$('reviewList').children].filter(x=>x.classList.contains('trade-row')&&x.style.display!=='none').length;
          return {scanned,formats,count,found,wrong,restored};
        }""")
        self.assertGreater(result["count"],0)
        self.assertLessEqual(result["count"],100)
        self.assertEqual(result["found"],result["count"])
        self.assertEqual(result["wrong"],0)
        self.assertEqual(result["restored"],result["count"])
        self.assertLess(result["scanned"],50000,
                        "Bulk render/search still linearly rescans inventory for each trade")
        self.assertLess(result["formats"],500,
                        "Identical financial values are formatted again for every row")
