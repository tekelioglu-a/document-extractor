"""Isolated physical fixtures and end-to-end PDF/corpus checks."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from importlib import import_module
from contextlib import closing

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
import parser as dex_parser
import geometry
from parser_context import ParserContext, NoMatch, optional, zero_or_more
from emitter import node
import pymupdf as pdf

ROOT=Path(__file__).resolve().parents[1]
PARAMS=dex_parser.load_parameters()


def glyph(i,c,x,y,s=10,font='Times',flags=0):
    return dict(id=str(i),unicode=c,origin=[x,y],bbox=[x,y-s,x+s*.4,y+1],size=s,font=font,flags=flags)


def line(i,value,x,y,s=10,font='Times',flags=0):
    return [glyph(f'{i}-{n}',c,x+n*s*.5,y,s,font,flags) for n,c in enumerate(value)]


def page(gs,images=(),paths=(),number=1):
    return dict(number=number,width=600,height=800,glyphs=gs,images=list(images),paths=list(paths))


def descendants(n,kind):
    return ([n] if n['type']==kind else [])+[x for c in n['children'] for x in descendants(c,kind)]


def parse(gs,images=(),paths=()):
    result=dex_parser.document(dict(pages=[page(gs,images,paths)]),PARAMS)
    dex_parser.validate(result)
    return result


class LayoutTests(unittest.TestCase):
    def test_grammar_functions(self):
        names=re.findall(r'^([a-z_]+)\s*\n\s*:',(ROOT/'grammar.txt').read_text(),re.M)
        self.assertTrue(names)
        self.assertEqual([], [n for n in names if not callable(getattr(dex_parser,n,None))])
        self.assertEqual(22,len(PARAMS['maths']['protected_operators']))

    def test_rollback_scope_and_nullable(self):
        ctx=ParserContext(page(line('a','abc',30,100)),PARAMS)
        def bad(ctx):
            ctx.consume(ctx.available()[:1])
            raise NoMatch()
        self.assertIsNone(optional(ctx,bad))
        self.assertEqual(3,len(ctx.available()))
        self.assertEqual([],zero_or_more(ctx,lambda c:node('empty')))
        with ctx.scope(ctx.available()[:1]):
            self.assertEqual(1,len(ctx.available()))
        self.assertEqual(3,len(ctx.available()))

    def test_threefold_gap(self):
        self.assertFalse(geometry.gap_boundary(5,14.99,3))
        self.assertTrue(geometry.gap_boundary(5,15,3))
        self.assertFalse(geometry.gap_boundary(0,100,3))
        items=[dict(id=str(i),bbox=[x,0,x+10,10]) for i,x in enumerate([0,15,30,55])]
        self.assertEqual(['0','1','2'],[x['id'] for x in geometry.expand(items[0],items,3)])

    def test_paragraphs(self):
        gs=line('a','First indented line',40,100)+line('b','Continuation of first paragraph.',30,112)+line('c','Next indented paragraph',40,136)+line('d','Another continuation.',30,148)
        doc=parse(gs)
        self.assertEqual(2,len(descendants(doc,'paragraph')))
        self.assertEqual(2,len(descendants(doc,'line_break')))

    def test_small_font_change(self):
        doc=parse(line('a','First line of text',30,100)+line('b','Next line of text',30,112,10.1))
        self.assertEqual(1,len(descendants(doc,'paragraph')))

    def test_list_items(self):
        gs=line('a','• First item',30,100)+line('b','continues here.',40,112)+line('c','• Second item',30,124)+line('d','continues here too.',40,136)
        doc=parse(gs)
        self.assertEqual(2,len(descendants(doc,'list_item')))
        self.assertEqual(2,len(descendants(doc,'paragraph')))

    def test_nested_equal_sized_subscripts(self):
        gs=[glyph(i,c,20+4*i,150+2*i) for i,c in enumerate('xnSk')]
        doc=parse(gs)
        self.assertEqual(3,len(descendants(doc,'msub')))
        self.assertIn('<msub><mi>x</mi><msub><mi>n</mi><msub><mi>S</mi><mi>k</mi>',descendants(doc,'mathml_expression')[0]['mathml'])

    def test_nested_superscripts(self):
        gs=[glyph(i,c,20+4*i,150-2*i) for i,c in enumerate('xabc')]
        doc=parse(gs)
        self.assertEqual(3,len(descendants(doc,'msup')))

    def test_left_right_scripts(self):
        gs=[glyph('left','a',20,153,6),glyph('base','X',25,150,12),glyph('right','b',30,145,6)]
        doc=parse(gs)
        self.assertEqual(1,len(descendants(doc,'mmultiscripts')))

    def test_operator_limits(self):
        gs=[glyph(1,'∑',20,150,18),glyph(2,'n',25,137,8),glyph(3,'i',25,160,8),glyph(4,'x',42,150,10)]
        doc=parse(gs)
        expr=descendants(doc,'munderover')[0]
        self.assertEqual(['∑','i','n'],[a['value'] for a in expr['children']])

    def test_table_sibling_cells(self):
        gs=[]
        for i,(a,b,c) in enumerate([('Material','Value','Unit'),('Copper','12','Ohm'),('Iron','10','Ohm')]):
            gs+=line(f'a{i}',a,40,120+14*i)+line(f'b{i}',b,150+(.1 if i%2 else 0),120+14*i)+line(f'c{i}',c,240,120+14*i)
        doc=parse(gs)
        self.assertEqual(1,len(descendants(doc,'table')))
        self.assertEqual(3,len(descendants(doc,'table_row')))
        self.assertEqual(9,len(descendants(doc,'table_cell')))
        for cell in descendants(doc,'table_cell'):
            ids=[g['objects'][0].split('-')[0] for g in descendants(cell,'glyph')]
            self.assertEqual(1,len(set(ids)))

    def test_figure_label_caption(self):
        gs=line('label','Voltage',70,140)+line('caption','Fig. 1. Output voltage',50,240)
        doc=parse(gs,[dict(id='image1',bbox=[50,100,250,220])])
        self.assertEqual(1,len(descendants(doc,'figure')))
        self.assertEqual(1,len(descendants(doc,'figure_text_label')))
        self.assertEqual(1,len(descendants(doc,'figure_caption')))
        coord=descendants(doc,'coordinates')[0]
        self.assertEqual(20,coord['x'])
        self.assertEqual(30,coord['y'])

    def test_staggered_columns_and_full_width_heading(self):
        gs=line('title','A sufficiently wide document title',40,75,17)
        for i in range(4):
            gs+=line(f'l{i}','Left column with continuous text.',40,130+14*i)
            gs+=line(f'r{i}','Right column with continuous text.',315,131+14*i)
        doc=parse(gs)
        regions=descendants(doc,'layout_region')
        self.assertTrue(any(len(n['children'])==2 for n in regions))
        for col in descendants(doc,'column'):
            ids=[g['objects'][0] for g in descendants(col,'glyph') if g.get('objects')]
            self.assertFalse(any(x.startswith('l') for x in ids) and any(x.startswith('r') for x in ids))

    def test_monospace_table_with_spaces(self):
        gs=line('a','Name    Value',40,110,font='Courier',flags=8)+line('b','Iron    12345',40,124,font='Courier',flags=8)+line('c','Gold    54321',40,138,font='Courier',flags=8)
        doc=parse(gs)
        self.assertEqual(6,len(descendants(doc,'table_cell')))

    def test_multiline_table_cell(self):
        gs=line('a0','Name',40,100)+line('b0','Value',180,100)+line('a1','Iron',40,114)+line('a2','note',40,128)+line('a3','Gold',40,142)+line('b3','12345',180,142)
        doc=parse(gs)
        self.assertEqual(1,len(descendants(doc,'table')))
        self.assertTrue(any(len(descendants(c,'line_break'))>0 for c in descendants(doc,'table_cell')))

    def test_gap_between_caption_and_label(self):
        gs=line('la','(a)',70,225)+line('caption','Fig. 1. Output voltage',50,250)
        doc=parse(gs,[dict(id='image1',bbox=[50,100,250,220])])
        self.assertEqual(1,len(descendants(doc,'subfigure_marker')))
        self.assertEqual(1,len(descendants(doc,'figure_caption')))

    def test_fraction(self):
        gs=[glyph('num','a',70,140,8),glyph('den','b',70,151,8)]
        doc=parse(gs,paths=[dict(id='bar',rect=[67,144,76,144.4])])
        self.assertEqual(1,len(descendants(doc,'mfrac')))

    def test_fenced_maths_array(self):
        left=glyph('l','[',40,145,32);left['bbox']=[40,112,45,146]
        right=glyph('r',']',145,145,32);right['bbox']=[145,112,150,146]
        gs=[left,right,glyph('a','a',60,125),glyph('b','b',110,125),
             glyph('c','c',60,140),glyph('d','d',110,140)]
        doc=parse(gs)
        self.assertEqual(1,len(descendants(doc,'mtable')))
        self.assertFalse(descendants(doc,'table'))

    def test_real_pdf_extraction_and_layout(self):
        extractor=import_module('pdf2json')
        catalogue=import_module('glyph-catalogue')
        review=import_module('cli-glyph-review')
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); output=root/'out'; glyphdir=root/'glyphs'
            database=catalogue.database_path(glyphdir,create=True)
            with closing(catalogue.connect(database)) as db:
                db.executescript(catalogue.SCHEMA)
                for filename,lines in [('prose',[(50,110,'A paragraph with several words.'),(40,123,'This is the continuation.'),(50,160,'A second paragraph.')]),('table',[(40,110,'Material'),(180,110,'Value'),(40,125,'Copper'),(180,125,'12'),(40,140,'Iron'),(180,140,'10')])]:
                    source=root/(filename+'.pdf')
                    with pdf.open() as d:
                        p=d.new_page(width=600,height=800)
                        for x,y,t in lines:
                            p.insert_text((x,y),t,fontsize=10)
                        d.save(source)
                    p=extractor.page_data((str(source),0))
                    physical=output/filename/'physical.json'
                    physical.parent.mkdir(parents=True)
                    offsets=extractor.write_document(physical,dict(format='dex-physical',source=source.name,metadata={},source_metadata={},fonts={}),[p],extractor.encode)
                    catalogue.catalogue_document(db,physical.resolve(),offsets)
                db.commit()
            self.assertEqual(0,dex_parser.page_layout(None,output,glyphdir,True))
            with closing(catalogue.connect(database)) as db:
                for record in catalogue.catalogued_documents(db,output):
                    payload=review.registered_page(db,record,1)
                    self.assertIsNotNone(payload['layout'])
                    self.assertEqual([],payload['layout']['unassigned'])
                    self.assertIn('trace',payload['layout'])
                    kind='table' if record['source']=='table.pdf' else 'paragraph'
                    self.assertTrue(descendants(payload['layout'],kind))


if __name__=='__main__':
    unittest.main()
