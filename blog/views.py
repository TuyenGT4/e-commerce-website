from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from blog import forms as blog_forms
from blog import models as blog_models
from plugin.form_errors import add_form_errors
from plugin.paginate_queryset import paginate_queryset
from plugin.rate_limit import rate_limit
from store.forms import valid_ids
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST

def blog_list(request):
    blogs_list = blog_models.Blog.objects.filter(status="Published").order_by('-date') 
    blogs = paginate_queryset(request, blogs_list, 10)

    context = {
        'blogs': blogs,
        'blogs_list': blogs_list,
    }
    return render(request, 'blog/blog_list.html', context)

def blog_detail(request, slug):
    blog = get_object_or_404(blog_models.Blog, slug=slug, status="Published") 
    comments = blog.comments.filter(approved=True)  

    liked = False
    if blog.likes.filter(id=request.user.id).exists():
        liked = True

    context = {
        'blog': blog,
        'comments': comments,
        'liked': liked,
        'total_likes': blog.total_likes(),
    }
    return render(request, 'blog/blog_detail.html', context)

@rate_limit("create_comment")
def create_comment(request, slug):
    blog = get_object_or_404(blog_models.Blog, slug=slug, status="Published")
    if request.method == 'POST':
        form = blog_forms.CommentForm(request.POST)
        if form.is_valid():
            comment = form.save(commit=False)
            comment.blog = blog
            comment.save()
            messages.success(request, "Comment created, awaiting moderation!")
        else:
            add_form_errors(request, form)

    return redirect('blog:blog_detail', slug=blog.slug)

@require_POST
@login_required
def like_blog(request):
    """Bấm lần đầu là thích, lần sau là bỏ thích. AJAX nhận JSON, form thường quay lại bài viết."""
    blog = get_object_or_404(
        blog_models.Blog, id__in=valid_ids([request.POST.get('blog_id', '')]), status="Published"
    )
    if blog.likes.filter(id=request.user.id).exists():
        blog.likes.remove(request.user)
        liked = False
    else:
        blog.likes.add(request.user)
        liked = True
    
    context = {
        'total_likes': blog.total_likes(),
        'liked': liked,
    }

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse(context)

    return redirect('blog:blog_detail', slug=blog.slug)
