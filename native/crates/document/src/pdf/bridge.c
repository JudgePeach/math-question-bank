/* Keep the entire setjmp/longjmp and object ownership boundary in C.
 * The input is held by Rust until mb_pdf_close. One thread per handle. */
#include <mupdf/fitz.h>
#include <stdlib.h>
#include <stdint.h>
#include <stddef.h>
#include <math.h>
#include <string.h>

#define MEMORY_LIMIT ((size_t)192 * 1024 * 1024)
#ifdef _MSC_VER
/* Windows malloc preserves at most 16-byte alignment. */
typedef union { unsigned char pad[16]; size_t size; } header;
#else
typedef union { max_align_t alignment; size_t size; } header;
#endif
typedef struct {
    fz_context *ctx;
    fz_document *doc;
    fz_buffer *output;
    size_t used;
    unsigned int warnings, open_warnings;
} mb_pdf;

static void *mb_alloc(void *u, size_t size) {
    mb_pdf *h = u;
    if (size > MEMORY_LIMIT - h->used || sizeof(header) > MEMORY_LIMIT - h->used - size)
        return NULL;
    header *p = malloc(sizeof(header) + size);
    if (!p) return NULL;
    p->size = size;
    h->used += size + sizeof(header);
    return p + 1;
}
static void mb_free(void *u, void *ptr) {
    if (!ptr) return;
    header *p = (header*)ptr - 1;
    ((mb_pdf*)u)->used -= p->size + sizeof(header);
    free(p);
}
static void *mb_realloc(void *u, void *ptr, size_t size) {
    if (!ptr) return mb_alloc(u, size);
    if (!size) { mb_free(u, ptr); return NULL; }
    mb_pdf *h = u;
    header *p = (header*)ptr - 1;
    size_t old = p->size;
    if (size > old && size - old > MEMORY_LIMIT - h->used) return NULL;
    p = realloc(p, size + sizeof(header));
    if (!p) return NULL;
    p->size = size;
    h->used = h->used - old + size;
    return p + 1;
}
static void notice(void *u, const char *unused) {
    (void)unused;
    ((mb_pdf*)u)->warnings = 1;
}
static int bounded_rect(fz_rect r) {
    return isfinite(r.x0) && isfinite(r.y0) && isfinite(r.x1) && isfinite(r.y1)
        && fabsf(r.x0) <= 32768 && fabsf(r.x1) <= 32768
        && fabsf(r.y0) <= 32768 && fabsf(r.y1) <= 32768;
}
void mb_pdf_close(mb_pdf *h) {
    if (!h) return;
    if (h->ctx) {
        fz_drop_buffer(h->ctx, h->output);
        fz_drop_document(h->ctx, h->doc);
        fz_drop_context(h->ctx);
    }
    free(h);
}
const char *mb_pdf_version(void) { return FZ_VERSION; }
mb_pdf *mb_pdf_open(const unsigned char *bytes, size_t len, int *pages) {
    mb_pdf *h = calloc(1,sizeof(*h));
    if (!h) return NULL;
    fz_alloc_context alloc = {h, mb_alloc, mb_realloc, mb_free};
    fz_context *ctx = h->ctx = fz_new_context(&alloc, NULL, 32 << 20);
    if (!ctx) { mb_pdf_close(h); return NULL; }
    fz_set_error_callback(ctx, notice, h);
    fz_set_warning_callback(ctx, notice, h);
    fz_stream *stream = NULL;
    fz_var(stream);
    fz_try(ctx) {
        fz_register_document_handlers(ctx);
        stream = fz_open_memory(ctx, bytes, len);
        h->doc = fz_open_document_with_stream(ctx, "application/pdf", stream);
        if (fz_needs_password(ctx, h->doc)) {
            *pages = -2;
        } else {
            *pages = fz_count_pages(ctx, h->doc);
        }
        fz_flush_warnings(ctx);
        h->open_warnings = h->warnings;
    }
    fz_always(ctx) { fz_drop_stream(ctx, stream); }
    fz_catch(ctx) { fz_ignore_error(ctx); *pages = -1; }
    if (*pages < 1 || *pages > 10000) { mb_pdf_close(h); return NULL; }
    return h;
}

typedef struct {
    const unsigned char *bytes;
    size_t len;
    float bounds[4], bbox[4];
    int pixels[4];
    int warnings;
} mb_result;
static void put_rect(float *out, fz_rect r) {
    out[0]=r.x0; out[1]=r.y0; out[2]=r.x1; out[3]=r.y1;
}
static void append_rect(fz_context *ctx, fz_buffer *b, fz_rect r) {
    if (!bounded_rect(r)) fz_throw(ctx,FZ_ERROR_LIMIT,"invalid geometry");
    /* Use IEEE bits, not a locale/PDF-formatted decimal, across the internal ABI. */
    float f[4]={r.x0,r.y0,r.x1,r.y1}; uint32_t v[4]; memcpy(v,f,sizeof(v));
    fz_append_printf(ctx,b,"[%u,%u,%u,%u]",v[0],v[1],v[2],v[3]);
}
/* Emit Unicode scalar arrays so no text can affect JSON syntax. */
static void describe(fz_context *ctx, fz_stext_page *st, fz_buffer *out) {
    int items=0, glyphs=0;
    fz_stext_char *previous_visible=NULL;
    fz_append_byte(ctx,out,'[');
    for (fz_stext_block *b=st->first_block; b; b=b->next) {
        if (b->type == FZ_STEXT_BLOCK_TEXT) {
            for (fz_stext_line *l=b->u.t.first_line; l; l=l->next) {
                if (++items > 10000) fz_throw(ctx,FZ_ERROR_LIMIT,"too many lines");
                if (items>1) fz_append_byte(ctx,out,',');
                fz_append_string(ctx,out,"[0,");
                append_rect(ctx,out,l->bbox);
                int script=0,unknown=0;
                fz_append_string(ctx,out,",[");
                for (fz_stext_char *ch=l->first_char, *prev=NULL; ch; ch=ch->next) {
                    if (++glyphs>65536) fz_throw(ctx,FZ_ERROR_LIMIT,"too many characters");
                    if (prev) {
                        fz_append_byte(ctx,out,',');
                        /* Baseline-normal component remains valid on rotated pages. */
                        float delta=(ch->origin.y-prev->origin.y)*l->dir.x
                                   -(ch->origin.x-prev->origin.x)*l->dir.y;
                        float size=fmaxf(prev->size,ch->size);
                        if (size>0 && fminf(prev->size,ch->size)<.86f*size && fabsf(delta)>.15f*size)
                            script=1;
                    }
                    /* MuPDF may put a small superscript into its own line. */
                    if (previous_visible && (ch->c>=48 && ch->c<=57)) {
                        float dx=ch->origin.x-previous_visible->origin.x, dy=ch->origin.y-previous_visible->origin.y;
                        float along=dx*l->dir.x+dy*l->dir.y, normal=dy*l->dir.x-dx*l->dir.y, sz=previous_visible->size;
                        if (sz>0 && ch->size>=.40f*sz && ch->size<=.86f*sz && along>=0 && along<=1.2f*sz
                            && fabsf(normal)>.15f*sz && fabsf(normal)<.9f*sz) script=1;
                    }
                    if (ch->c>32) previous_visible=ch;
                    if (ch->flags & (FZ_STEXT_UNICODE_IS_CID|FZ_STEXT_UNICODE_IS_GID)
                        || !(ch->flags & (FZ_STEXT_FILLED|FZ_STEXT_STROKED))
                        || (ch->argb >> 24)==0) unknown=1;
                    fz_append_printf(ctx,out,"%d",ch->c);
                    prev=ch;
                }
                fz_append_printf(ctx,out,"],%d,%d]",script,unknown);
            }
        } else {
            if (++items>10000) fz_throw(ctx,FZ_ERROR_LIMIT,"too many blocks");
            if (items>1) fz_append_byte(ctx,out,',');
            fz_append_printf(ctx,out,"[%d,",b->type);
            append_rect(ctx,out,b->bbox);
            fz_append_byte(ctx,out,']');
        }
    }
    fz_append_byte(ctx,out,']');
}
int mb_pdf_page(mb_pdf *h, int index, int dpi, const float *clip, mb_result *result) {
    fz_context *ctx=h->ctx;
    fz_page *page=NULL;
    fz_pixmap *pix=NULL;
    fz_device *dev=NULL;
    fz_stext_page *st=NULL;
    int status=0;
    fz_var(page); fz_var(pix); fz_var(dev); fz_var(st); fz_var(status);
    fz_drop_buffer(ctx,h->output); h->output=NULL;
    h->warnings=h->open_warnings;
    fz_try(ctx) {
        page=fz_load_page(ctx,h->doc,index);
        fz_rect bounds=fz_bound_page(ctx,page);
        if (!bounded_rect(bounds) || !(bounds.x1>bounds.x0 && bounds.y1>bounds.y0))
            fz_throw(ctx,FZ_ERROR_LIMIT,"invalid page");
        put_rect(result->bounds,bounds);
        if (!dpi) {
            fz_stext_options opts={0};
            opts.flags=FZ_STEXT_PRESERVE_IMAGES|FZ_STEXT_COLLECT_VECTORS|FZ_STEXT_MEDIABOX_CLIP
                |FZ_STEXT_PRESERVE_LIGATURES|FZ_STEXT_PRESERVE_WHITESPACE;
            st=fz_new_stext_page_from_page(ctx,page,&opts);
            h->output=fz_new_buffer(ctx,4096);
            describe(ctx,st,h->output);
        } else {
            fz_rect region=bounds;
            if (clip) {
                region=fz_make_rect(clip[0],clip[1],clip[2],clip[3]);
                if (!bounded_rect(region) || !(region.x1>region.x0 && region.y1>region.y0)
                    || !fz_contains_rect(bounds,region)) {
                    status=2; fz_throw(ctx,FZ_ERROR_ARGUMENT,"invalid clip");
                }
            }
            put_rect(result->bbox,region);
            fz_matrix ctm=fz_scale(dpi/72.f,dpi/72.f);
            fz_irect box=fz_round_rect(fz_transform_rect(region,ctm));
            int w=box.x1-box.x0, height=box.y1-box.y0;
            if (w<1 || height<1 || w>8192 || height>8192 || (int64_t)w*height>8000000) {
                status=3; fz_throw(ctx,FZ_ERROR_LIMIT,"render size");
            }
            result->pixels[0]=box.x0; result->pixels[1]=box.y0;
            result->pixels[2]=box.x1; result->pixels[3]=box.y1;
            pix=fz_new_pixmap_with_bbox(ctx,fz_device_rgb(ctx),box,NULL,0);
            fz_clear_pixmap_with_value(ctx,pix,255);
            fz_set_pixmap_resolution(ctx,pix,dpi,dpi);
            dev=fz_new_draw_device(ctx,ctm,pix);
            const fz_matrix identity={1,0,0,1,0,0};
            fz_run_page(ctx,page,dev,identity,NULL);
            fz_close_device(ctx,dev);
            const fz_color_params color={FZ_RI_RELATIVE_COLORIMETRIC,1,0,0};
            h->output=fz_new_buffer_from_pixmap_as_png(ctx,pix,color);
        }
        fz_flush_warnings(ctx);
        result->warnings=h->warnings!=0;
        unsigned char *p=NULL;
        result->len=fz_buffer_storage(ctx,h->output,&p);
        result->bytes=p;
        if (!result->len || result->len > (12u << 20)) fz_throw(ctx,FZ_ERROR_LIMIT,"output limit");
    }
    fz_always(ctx) {
        fz_drop_device(ctx,dev); fz_drop_pixmap(ctx,pix);
        fz_drop_stext_page(ctx,st); fz_drop_page(ctx,page);
    }
    fz_catch(ctx) { fz_ignore_error(ctx); if (!status) status=1; }
    return status;
}
